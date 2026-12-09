"""Conexión, migraciones seguras y respaldo en caliente SQLite con SQLAlchemy."""

from __future__ import annotations

from datetime import date, timedelta
import sqlite3
import tempfile
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.config import settings


class Base(DeclarativeBase):
    """Clase base declarativa para los modelos ORM."""


def build_engine(database_url: str) -> Engine:
    """Crea un motor SQLite optimizado para uso local concurrente."""
    connect_args = {"check_same_thread": False}
    engine_kwargs: dict = {"connect_args": connect_args, "future": True}

    if database_url == "sqlite:///:memory:":
        engine_kwargs["poolclass"] = StaticPool

    eng = create_engine(database_url, **engine_kwargs)

    @event.listens_for(eng, "connect")
    def _set_sqlite_pragmas(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON;")
        if database_url != "sqlite:///:memory:":
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

    return eng


engine = build_engine(settings.database_url)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, class_=Session)


def _split_nombre_completo(full_name: str) -> tuple[str, str]:
    """Divide un nombre completo heredado en (nombre, apellidos) de forma razonable."""
    parts = [p for p in (full_name or "").strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    if len(parts) == 2:
        return parts[0], parts[1]
    if len(parts) == 3:
        return parts[0], " ".join(parts[1:])
    return " ".join(parts[:-2]), " ".join(parts[-2:])


def ensure_schema_migrations(target_engine: Engine = engine) -> list[str]:
    """Aplica migraciones aditivas seguras en SQLite sin perder registros existentes."""
    applied: list[str] = []
    inspector = inspect(target_engine)
    if "prestadores" not in inspector.get_table_names():
        return applied

    columns = {col["name"] for col in inspector.get_columns("prestadores")}

    if "horas_previas" not in columns:
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE prestadores "
                    "ADD COLUMN horas_previas FLOAT NOT NULL DEFAULT 0.0"
                )
            )
        applied.append("prestadores.horas_previas")

    added_name_cols = False
    if "nombre" not in columns:
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE prestadores "
                    "ADD COLUMN nombre VARCHAR(100) NOT NULL DEFAULT ''"
                )
            )
        applied.append("prestadores.nombre")
        added_name_cols = True

    if "apellidos" not in columns:
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE prestadores "
                    "ADD COLUMN apellidos VARCHAR(120) NOT NULL DEFAULT ''"
                )
            )
        applied.append("prestadores.apellidos")
        added_name_cols = True

    if "ocupacion" not in columns:
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "ALTER TABLE prestadores "
                    "ADD COLUMN ocupacion VARCHAR(64) NOT NULL DEFAULT 'Servicio Social'"
                )
            )
        applied.append("prestadores.ocupacion")

    # Rellenar nombre/apellidos para registros heredados si están vacíos
    if added_name_cols:
        with target_engine.begin() as conn:
            rows = conn.execute(
                text(
                    "SELECT id, nombre_completo, nombre, apellidos FROM prestadores "
                    "WHERE nombre = '' AND nombre_completo != ''"
                )
            ).fetchall()
            for row in rows:
                pid, full_name, _n, _a = row
                nom, ape = _split_nombre_completo(str(full_name))
                conn.execute(
                    text(
                        "UPDATE prestadores SET nombre = :nom, apellidos = :ape "
                        "WHERE id = :pid"
                    ),
                    {"nom": nom, "ape": ape, "pid": pid},
                )

    return applied


def create_sqlite_backup_bytes(db_path: Path | None = None) -> bytes:
    """Crea una copia consistente de SQLite en caliente (seguro con modo WAL)."""
    target_path = db_path or settings.database_path
    if str(target_path) == ":memory:":
        # Respaldo de base de datos en memoria usando la conexión raw del engine
        raw_conn = engine.raw_connection()
        try:
            with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                dst = sqlite3.connect(str(tmp_path))
                try:
                    raw_conn.backup(dst)
                finally:
                    dst.close()
                return tmp_path.read_bytes()
            finally:
                tmp_path.unlink(missing_ok=True)
        finally:
            raw_conn.close()

    if not target_path.exists():
        raise FileNotFoundError(f"No se encontró el archivo de base de datos en {target_path}")

    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        tmp_path = Path(tmp.name)

    try:
        src = sqlite3.connect(str(target_path))
        dst = sqlite3.connect(str(tmp_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return tmp_path.read_bytes()
    finally:
        tmp_path.unlink(missing_ok=True)


def ensure_daily_backup(
    db_path: Path | None = None,
    retention_days: int | None = None,
) -> Path | None:
    """Crea un respaldo automático diario en data/backups/ y conserva los últimos N días."""
    target_path = db_path or settings.database_path
    keep_days = (
        retention_days
        if retention_days is not None
        else settings.auto_backup_retention_days
    )
    if str(target_path) == ":memory:" or keep_days <= 0 or not target_path.exists():
        return None

    backups_dir = target_path.parent / "backups"
    backups_dir.mkdir(parents=True, exist_ok=True)
    hoy = date.today()
    backup_file = backups_dir / f"checador_{hoy.isoformat()}.db"

    if not backup_file.exists():
        tmp_file = backups_dir / f".checador_{hoy.isoformat()}.tmp"
        src = sqlite3.connect(str(target_path))
        dst = sqlite3.connect(str(tmp_file))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        tmp_file.replace(backup_file)

    # Limpiar respaldos más antiguos que retention_days
    cutoff = hoy - timedelta(days=keep_days)
    for old_file in backups_dir.glob("checador_*.db"):
        stem = old_file.stem.replace("checador_", "", 1)
        try:
            file_date = date.fromisoformat(stem)
        except ValueError:
            continue
        if file_date < cutoff:
            old_file.unlink(missing_ok=True)

    return backup_file


def get_db() -> Generator[Session, None, None]:
    """Dependencia de FastAPI para inyectar una sesión SQLAlchemy por petición."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

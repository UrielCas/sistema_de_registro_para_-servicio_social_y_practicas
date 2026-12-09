"""Script de inicialización de la base de datos SQLite y modelo facial opcional."""

from __future__ import annotations

import argparse
import sys

from app import models  # noqa: F401 - asegura el registro de todas las tablas
from app.config import settings
from app.database import Base, SessionLocal, engine, ensure_schema_migrations
from app.services import ensure_default_admin


def init_database() -> None:
    """Crea las tablas SQLite y aplica migraciones seguras."""
    Base.metadata.create_all(bind=engine)
    migrated = ensure_schema_migrations(engine)
    db = SessionLocal()
    try:
        ensure_default_admin(db)
        print(f"[OK] Base de datos lista en: {settings.database_path}")
        if migrated:
            print(f"[OK] Migraciones aplicadas: {', '.join(migrated)}")
        if settings.admin_auth_enabled:
            print(
                f"[OK] Modo con login activo (usuario inicial: '{settings.default_admin_user}')."
            )
        else:
            print("[OK] Acceso directo al panel de administración (sin login).")
    finally:
        db.close()


def preload_face_model() -> None:
    """Opcionalmente pre-descarga el modelo InsightFace para evitar espera en el primer uso."""
    from app.face_engine import face_engine

    print(f"[INFO] Inicializando modelo facial '{settings.insightface_model}' (CPU/ONNX)...")
    ok, msg = face_engine.ensure_loaded()
    if ok:
        print(f"[OK] {msg}")
    else:
        print(f"[AVISO] No se pudo pre-cargar el modelo facial ahora: {msg}")
        print(
            "[AVISO] El sistema seguirá funcionando (incluyendo Registro con Nombre) y "
            "volverá a intentar cargar el modelo cuando haya conexión o dependencias completas."
        )


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Inicializa la base de datos y opcionalmente pre-descarga el modelo facial."
    )
    parser.add_argument(
        "--preload-model",
        action="store_true",
        help="Descarga y valida el modelo de InsightFace al finalizar la inicialización.",
    )
    args = parser.parse_args()

    init_database()
    if args.preload_model:
        preload_face_model()
    return 0


if __name__ == "__main__":
    sys.exit(main())

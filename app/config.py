"""Configuración centralizada con carga de archivo .env y variables de entorno."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - fallback si python-dotenv no está instalado
    def load_dotenv(*_args, **_kwargs) -> bool:
        return False


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _get_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def _get_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _get_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def _resolve_path(raw_path: str) -> Path:
    path = Path(raw_path)
    if not path.is_absolute():
        path = BASE_DIR / path
    return path


@dataclass(frozen=True)
class Settings:
    app_title: str
    municipality_name: str
    host: str
    port: int
    database_path: Path
    database_url: str
    secret_key: str
    admin_auth_enabled: bool
    session_expire_hours: int
    default_admin_user: str
    default_admin_pass: str
    kiosk_admin_pin: str
    kiosk_allow_quick_register: bool
    auto_backup_retention_days: int
    camera_mode: str
    camera_index: int
    camera_width: int
    camera_height: int
    insightface_model: str
    insightface_root: Path
    face_similarity_threshold: float
    face_duplicate_threshold: float
    face_det_score_threshold: float
    liveness_enabled: bool
    liveness_min_frames: int
    liveness_min_motion: float
    liveness_max_motion: float
    liveness_min_sharpness: float
    cooldown_minutes: int
    only_weekdays: bool
    max_session_hours: float
    default_horas_meta: int
    default_horas_meta_practicas: int


def load_settings() -> Settings:
    db_path_raw = os.getenv("DATABASE_PATH", "data/checador.db")
    if db_path_raw == ":memory:":
        db_path = Path(":memory:")
        db_url = "sqlite:///:memory:"
    else:
        db_path = _resolve_path(db_path_raw)
        db_path.parent.mkdir(parents=True, exist_ok=True)
        # SQLAlchemy requiere barras normales incluso en Windows
        db_url = f"sqlite:///{db_path.as_posix()}"

    model_root = _resolve_path(os.getenv("INSIGHTFACE_ROOT", "models_cache"))
    model_root.mkdir(parents=True, exist_ok=True)

    camera_mode = os.getenv("CAMERA_MODE", "browser").strip().lower()
    if camera_mode not in {"browser", "opencv"}:
        camera_mode = "browser"

    return Settings(
        app_title=os.getenv("APP_TITLE", "Control de Asistencia — Servicio Social y Prácticas"),
        municipality_name=os.getenv("MUNICIPALITY_NAME", "Gobierno de Poza Rica — H. Ayuntamiento 2026-2029"),
        host=os.getenv("HOST", "127.0.0.1"),
        port=_get_int("PORT", 8000),
        database_path=db_path,
        database_url=db_url,
        secret_key=os.getenv(
            "SECRET_KEY",
            "clave-local-ayuntamiento-servicio-social-2026",
        ),
        # Protegido con usuario/contraseña por defecto para evitar acceso de alumnos a /admin
        admin_auth_enabled=_get_bool("ADMIN_AUTH_ENABLED", True),
        session_expire_hours=_get_int("SESSION_EXPIRE_HOURS", 12),
        default_admin_user=os.getenv("DEFAULT_ADMIN_USER", "admin"),
        default_admin_pass=os.getenv("DEFAULT_ADMIN_PASS", "admin123"),
        kiosk_admin_pin=os.getenv("KIOSK_ADMIN_PIN", "1234").strip(),
        kiosk_allow_quick_register=_get_bool("KIOSK_ALLOW_QUICK_REGISTER", False),
        auto_backup_retention_days=_get_int("AUTO_BACKUP_RETENTION_DAYS", 15),
        camera_mode=camera_mode,
        camera_index=_get_int("CAMERA_INDEX", 0),
        camera_width=_get_int("CAMERA_WIDTH", 640),
        camera_height=_get_int("CAMERA_HEIGHT", 480),
        insightface_model=os.getenv("INSIGHTFACE_MODEL", "buffalo_s").strip(),
        insightface_root=model_root,
        face_similarity_threshold=_get_float("FACE_SIMILARITY_THRESHOLD", 0.48),
        face_duplicate_threshold=_get_float("FACE_DUPLICATE_THRESHOLD", 0.58),
        face_det_score_threshold=_get_float("FACE_DET_SCORE_THRESHOLD", 0.55),
        liveness_enabled=_get_bool("LIVENESS_ENABLED", True),
        liveness_min_frames=_get_int("LIVENESS_MIN_FRAMES", 3),
        liveness_min_motion=_get_float("LIVENESS_MIN_MOTION", 0.004),
        liveness_max_motion=_get_float("LIVENESS_MAX_MOTION", 0.22),
        liveness_min_sharpness=_get_float("LIVENESS_MIN_SHARPNESS", 20.0),
        cooldown_minutes=_get_int("COOLDOWN_MINUTES", 5),
        only_weekdays=_get_bool("ONLY_WEEKDAYS", True),
        max_session_hours=_get_float("MAX_SESSION_HOURS", 14.0),
        default_horas_meta=_get_int("DEFAULT_HORAS_META", 480),
        default_horas_meta_practicas=_get_int("DEFAULT_HORAS_META_PRACTICAS", 240),
    )


settings = load_settings()

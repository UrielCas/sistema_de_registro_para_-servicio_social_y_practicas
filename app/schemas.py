"""Esquemas Pydantic de entrada y salida para la API."""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models import OCUPACION_PRACTICAS, OCUPACION_SERVICIO_SOCIAL

OcupacionLiteral = Literal["Servicio Social", "Prácticas"]


def _normalize_ocupacion(raw: str | None) -> str:
    if not raw:
        return OCUPACION_SERVICIO_SOCIAL
    clean = " ".join(raw.strip().split()).lower()
    if clean in {
        "practicas",
        "prácticas",
        "practicas profesionales",
        "prácticas profesionales",
        "pp",
    }:
        return OCUPACION_PRACTICAS
    return OCUPACION_SERVICIO_SOCIAL


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=2, max_length=64)
    password: str = Field(..., min_length=4, max_length=128)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(..., min_length=4, max_length=128)
    new_password: str = Field(..., min_length=6, max_length=128)


class PinCheckInRequest(BaseModel):
    matricula: str = Field(..., min_length=2, max_length=64)
    pin: str = Field(..., min_length=4, max_length=4)

    @field_validator("matricula")
    @classmethod
    def clean_matricula(cls, v: str) -> str:
        return v.strip().upper()

    @field_validator("pin")
    @classmethod
    def validate_pin(cls, v: str) -> str:
        if not re.fullmatch(r"\d{4}", v.strip()):
            raise ValueError("El PIN de respaldo debe ser exactamente de 4 dígitos numéricos.")
        return v.strip()


class NameCheckInRequest(BaseModel):
    """Registro de respaldo seleccionando a la persona por nombre (sin cámara)."""

    prestador_id: int = Field(..., ge=1)
    admin_pin: str | None = Field(default=None, max_length=16)


class FacialRecognizeRequest(BaseModel):
    """Frames codificados en base64 (solo en RAM) o vacío si se usa cámara OpenCV local."""

    frames: list[str] = Field(default_factory=list)
    use_server_camera: bool = False


class FaceTrackRequest(BaseModel):
    """Un único cuadro ligero en RAM para dibujar la malla biométrica verde en vivo."""

    frame: str | None = None
    use_server_camera: bool = False


class EnrollSampleRequest(BaseModel):
    """Captura una muestra facial en memoria para el registro de 3 muestras."""

    session_id: str | None = None
    frame: str | None = None
    use_server_camera: bool = False


class QuickRegisterRequest(BaseModel):
    """Registro rápido desde el Kiosco (cuando la cámara detecta a alguien nuevo
    o cuando falla la cámara y se registra con nombre)."""

    nombre: str = Field(..., min_length=2, max_length=100)
    apellidos: str = Field(..., min_length=2, max_length=120)
    ocupacion: str = Field(default=OCUPACION_SERVICIO_SOCIAL)
    area_asignada: str = Field(..., min_length=2, max_length=140)
    institucion_educativa: str = Field(default="", max_length=180)
    matricula: str | None = Field(default=None, max_length=64)
    horas_meta: int | None = Field(default=None, ge=1, le=5000)
    horas_previas: float = Field(default=0.0, ge=0.0, le=5000.0)
    enrollment_session_id: str | None = None
    registrar_entrada_inmediata: bool = True

    @field_validator("nombre", "apellidos", "area_asignada", "institucion_educativa")
    @classmethod
    def clean_text(cls, v: str) -> str:
        return " ".join(v.strip().split())

    @field_validator("ocupacion")
    @classmethod
    def clean_ocupacion(cls, v: str) -> str:
        return _normalize_ocupacion(v)

    @field_validator("matricula")
    @classmethod
    def clean_matricula(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return v.strip().upper()

    @field_validator("horas_previas")
    @classmethod
    def round_horas_previas(cls, v: float) -> float:
        return round(float(v), 2)


class PrestadorCreateRequest(BaseModel):
    matricula: str | None = Field(default=None, max_length=64)
    nombre: str | None = Field(default=None, max_length=100)
    apellidos: str | None = Field(default=None, max_length=120)
    nombre_completo: str | None = Field(default=None, max_length=220)
    ocupacion: str = Field(default=OCUPACION_SERVICIO_SOCIAL)
    institucion_educativa: str = Field(default="", max_length=180)
    area_asignada: str = Field(..., min_length=2, max_length=140)
    horas_meta: int | None = Field(default=None, ge=1, le=5000)
    horas_previas: float = Field(default=0.0, ge=0.0, le=5000.0)
    pin_respaldo: str | None = Field(default=None, max_length=4)
    enrollment_session_id: str | None = None
    permitir_sin_rostro: bool = False

    @field_validator("matricula")
    @classmethod
    def clean_matricula(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        return v.strip().upper()

    @field_validator("nombre", "apellidos", "nombre_completo", "institucion_educativa", "area_asignada")
    @classmethod
    def clean_text(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return " ".join(v.strip().split())

    @field_validator("ocupacion")
    @classmethod
    def clean_ocupacion(cls, v: str) -> str:
        return _normalize_ocupacion(v)

    @field_validator("horas_previas")
    @classmethod
    def round_horas_previas(cls, v: float) -> float:
        return round(float(v), 2)

    @field_validator("pin_respaldo")
    @classmethod
    def validate_pin(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        if not re.fullmatch(r"\d{4}", v.strip()):
            raise ValueError("El PIN de respaldo debe tener exactamente 4 dígitos numéricos.")
        return v.strip()

    @model_validator(mode="after")
    def ensure_names(self) -> "PrestadorCreateRequest":
        nom = (self.nombre or "").strip()
        ape = (self.apellidos or "").strip()
        full = (self.nombre_completo or "").strip()
        if nom:
            self.nombre = nom
            self.apellidos = ape
            self.nombre_completo = f"{nom} {ape}".strip()
        elif full:
            parts = full.split()
            if len(parts) == 1:
                self.nombre = parts[0]
                self.apellidos = ""
            elif len(parts) == 2:
                self.nombre = parts[0]
                self.apellidos = parts[1]
            elif len(parts) == 3:
                self.nombre = parts[0]
                self.apellidos = " ".join(parts[1:])
            else:
                self.nombre = " ".join(parts[:-2])
                self.apellidos = " ".join(parts[-2:])
            self.nombre_completo = full
        else:
            raise ValueError("Debes proporcionar nombre y apellidos (o nombre completo).")

        if len(self.nombre_completo) < 3:
            raise ValueError("El nombre debe tener al menos 3 caracteres.")
        return self


class PrestadorUpdateRequest(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    apellidos: str | None = Field(default=None, max_length=120)
    nombre_completo: str | None = Field(default=None, min_length=3, max_length=220)
    ocupacion: str | None = Field(default=None)
    institucion_educativa: str | None = Field(default=None, max_length=180)
    area_asignada: str | None = Field(default=None, min_length=2, max_length=140)
    horas_meta: int | None = Field(default=None, ge=1, le=5000)
    horas_previas: float | None = Field(default=None, ge=0.0, le=5000.0)
    pin_respaldo: str | None = Field(default=None, max_length=4)
    activo: bool | None = None
    enrollment_session_id: str | None = None

    @field_validator("ocupacion")
    @classmethod
    def clean_ocupacion(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _normalize_ocupacion(v)

    @field_validator("horas_previas")
    @classmethod
    def round_horas_previas(cls, v: float | None) -> float | None:
        if v is None:
            return None
        return round(float(v), 2)

    @field_validator("pin_respaldo")
    @classmethod
    def validate_pin(cls, v: str | None) -> str | None:
        if v is None or v == "":
            return None
        if not re.fullmatch(r"\d{4}", v.strip()):
            raise ValueError("El PIN de respaldo debe tener exactamente 4 dígitos numéricos.")
        return v.strip()


class AsistenciaManualCreateRequest(BaseModel):
    prestador_id: int = Field(..., ge=1)
    hora_entrada: datetime
    hora_salida: datetime | None = None
    observaciones: str | None = Field(default=None, max_length=255)


class AsistenciaCorreccionRequest(BaseModel):
    hora_entrada: datetime | None = None
    hora_salida: datetime
    observaciones: str | None = Field(default=None, max_length=255)


class AttendanceActionResponse(BaseModel):
    status: Literal[
        "entrada",
        "salida",
        "cooldown",
        "no_match",
        "liveness_failed",
        "non_working_day",
        "error",
    ]
    message: str
    prestador_id: int | None = None
    matricula: str | None = None
    nombre: str | None = None
    apellidos: str | None = None
    nombre_completo: str | None = None
    ocupacion: str | None = None
    area_asignada: str | None = None
    hora: str | None = None
    horas_sesion: float | None = None
    horas_hoy: float | None = None
    horas_acumuladas: float | None = None
    horas_meta: int | None = None
    meta_completada: bool = False
    metodo_registro: str | None = None
    similitud: float | None = None
    segundos_restantes: int | None = None
    liveness_detail: str | None = None
    pending_enrollment_session_id: str | None = None


class PrestadorSummary(BaseModel):
    id: int
    matricula: str
    nombre: str
    apellidos: str
    nombre_completo: str
    ocupacion: str
    institucion_educativa: str
    area_asignada: str
    horas_meta: int
    horas_previas: float = 0.0
    horas_en_sistema: float = 0.0
    horas_acumuladas: float
    horas_restantes: float = 0.0
    porcentaje_avance: float
    tiene_biometria: bool
    activo: bool
    fecha_registro: datetime


class AsistenciaItem(BaseModel):
    id: int
    prestador_id: int
    matricula: str
    nombre_completo: str
    ocupacion: str
    institucion_educativa: str
    area_asignada: str
    fecha: date
    dia_semana: str
    hora_entrada: datetime
    hora_salida: datetime | None
    horas_sesion: float
    metodo_registro: str
    observaciones: str | None
    horas_acumuladas_prestador: float
    horas_meta_prestador: int
    porcentaje_avance: float

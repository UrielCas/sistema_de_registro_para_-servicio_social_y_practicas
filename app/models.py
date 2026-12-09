"""Modelos de base de datos SQLite (cumplimiento biométrico: sin fotos crudas)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base

OCUPACION_SERVICIO_SOCIAL = "Servicio Social"
OCUPACION_PRACTICAS = "Prácticas"
OCUPACIONES_VALIDAS = (OCUPACION_SERVICIO_SOCIAL, OCUPACION_PRACTICAS)


class Prestador(Base):
    """Persona registrada (Servicio Social o Prácticas) en el Ayuntamiento.

    Nota de privacidad: nunca se almacenan imágenes faciales crudas, únicamente
    el vector matemático (embedding float32 normalizado) en formato binario.
    """

    __tablename__ = "prestadores"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    matricula: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    nombre: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    apellidos: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    nombre_completo: Mapped[str] = mapped_column(String(220), nullable=False, index=True)
    ocupacion: Mapped[str] = mapped_column(
        String(64), nullable=False, default=OCUPACION_SERVICIO_SOCIAL, index=True
    )
    institucion_educativa: Mapped[str] = mapped_column(String(180), nullable=False, default="")
    area_asignada: Mapped[str] = mapped_column(String(140), nullable=False, index=True)
    horas_meta: Mapped[int] = mapped_column(Integer, nullable=False, default=480)
    horas_previas: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    face_embedding: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    pin_respaldo: Mapped[str] = mapped_column(String(256), nullable=False, default="")
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)
    fecha_registro: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )

    asistencias: Mapped[list["Asistencia"]] = relationship(
        "Asistencia",
        back_populates="prestador",
        cascade="all, delete-orphan",
        order_by="desc(Asistencia.hora_entrada)",
    )


class Asistencia(Base):
    """Registro diario de entrada y salida de un prestador."""

    __tablename__ = "asistencias"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    prestador_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("prestadores.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    fecha: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    hora_entrada: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    hora_salida: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    horas_sesion: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    metodo_registro: Mapped[str] = mapped_column(String(32), nullable=False, default="Facial")
    observaciones: Mapped[str | None] = mapped_column(String(255), nullable=True)

    prestador: Mapped["Prestador"] = relationship("Prestador", back_populates="asistencias")


class UsuarioAdmin(Base):
    """Cuenta administrativa local (opcional si ADMIN_AUTH_ENABLED=true)."""

    __tablename__ = "usuarios_admin"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    fecha_creacion: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.now
    )

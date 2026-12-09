"""Lógica de negocio: entradas/salidas, días hábiles (lunes-viernes), cooldown y horas."""

from __future__ import annotations

import secrets
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.config import settings
from app.models import (
    OCUPACION_PRACTICAS,
    OCUPACION_SERVICIO_SOCIAL,
    Asistencia,
    Prestador,
    UsuarioAdmin,
)
from app.security import hash_secret, verify_secret

DIAS_SEMANA_ES = (
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
)

AREAS_SUGERIDAS_AYUNTAMIENTO = (
    "Presidencia Municipal",
    "Secretaría General",
    "Tesorería",
    "Obras Públicas",
    "Recursos Humanos",
    "Sistemas / Informática",
    "Registro Civil",
    "Catastro",
    "Desarrollo Social",
    "Servicios Públicos",
    "Contraloría",
    "Jurídico",
    "Atención Ciudadana",
    "Protección Civil",
    "Cultura y Deporte",
)


def es_dia_habil(valor: date | datetime) -> bool:
    """Devuelve True si la fecha es de lunes (0) a viernes (4)."""
    d = valor.date() if isinstance(valor, datetime) else valor
    return d.weekday() < 5


def nombre_dia_es(valor: date | datetime) -> str:
    d = valor.date() if isinstance(valor, datetime) else valor
    return DIAS_SEMANA_ES[d.weekday()]


def default_horas_meta_para_ocupacion(ocupacion: str) -> int:
    if ocupacion == OCUPACION_PRACTICAS:
        return settings.default_horas_meta_practicas
    return settings.default_horas_meta


def generar_matricula_unica(db: Session, ocupacion: str = OCUPACION_SERVICIO_SOCIAL) -> str:
    """Genera una matrícula institucional legible cuando no se captura manualmente."""
    prefix = "PR" if ocupacion == OCUPACION_PRACTICAS else "SS"
    year = date.today().year
    base = f"{prefix}-{year}-"
    count = (
        db.query(func.count(Prestador.id))
        .filter(Prestador.matricula.like(f"{base}%"))
        .scalar()
        or 0
    )
    seq = int(count) + 1
    while True:
        candidate = f"{base}{seq:04d}"
        exists = (
            db.query(Prestador.id).filter(Prestador.matricula == candidate).first()
        )
        if not exists:
            return candidate
        seq += 1


def generar_pin_aleatorio_hash() -> str:
    pin = f"{secrets.randbelow(10000):04d}"
    return hash_secret(pin)


def get_areas_catalogo(db: Session) -> list[str]:
    """Devuelve áreas ya registradas en la BD combinadas con sugerencias del Ayuntamiento."""
    db_areas = {
        r[0].strip()
        for r in db.query(Prestador.area_asignada).distinct().all()
        if r[0] and r[0].strip()
    }
    return sorted(db_areas.union(AREAS_SUGERIDAS_AYUNTAMIENTO), key=lambda s: s.lower())


def get_areas_registradas(db: Session) -> list[str]:
    """Devuelve únicamente las áreas actualmente presentes en el padrón."""
    return sorted(
        {
            r[0].strip()
            for r in db.query(Prestador.area_asignada).distinct().all()
            if r[0] and r[0].strip()
        },
        key=lambda s: s.lower(),
    )


def ensure_default_admin(db: Session) -> UsuarioAdmin:
    """Crea el usuario administrador inicial si no existe ninguno en la BD."""
    existing = (
        db.query(UsuarioAdmin)
        .filter(UsuarioAdmin.username == settings.default_admin_user)
        .first()
    )
    if existing:
        return existing

    admin = UsuarioAdmin(
        username=settings.default_admin_user,
        password_hash=hash_secret(settings.default_admin_pass),
        activo=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def get_horas_en_sistema(db: Session, prestador_id: int) -> float:
    """Devuelve la suma de horas registradas en el sistema (sesiones) para un prestador."""
    total = (
        db.query(func.coalesce(func.sum(Asistencia.horas_sesion), 0.0))
        .filter(Asistencia.prestador_id == prestador_id)
        .scalar()
    )
    return round(float(total or 0.0), 2)


def get_horas_acumuladas(
    db: Session, prestador_id: int, horas_previas: float | None = None
) -> float:
    """Devuelve el total acumulado: horas_previas + suma de horas_sesion."""
    if horas_previas is None:
        prev = (
            db.query(Prestador.horas_previas)
            .filter(Prestador.id == prestador_id)
            .scalar()
        )
        prev_val = float(prev or 0.0)
    else:
        prev_val = float(horas_previas or 0.0)
    en_sistema = get_horas_en_sistema(db, prestador_id)
    return round(prev_val + en_sistema, 2)


def get_horas_hoy(db: Session, prestador_id: int, hoy: date) -> float:
    total = (
        db.query(func.coalesce(func.sum(Asistencia.horas_sesion), 0.0))
        .filter(
            Asistencia.prestador_id == prestador_id,
            Asistencia.fecha == hoy,
        )
        .scalar()
    )
    return round(float(total or 0.0), 2)


def get_horas_map(db: Session) -> dict[int, float]:
    """Devuelve {prestador_id: suma de horas_sesion registradas en el sistema}."""
    rows = (
        db.query(
            Asistencia.prestador_id,
            func.coalesce(func.sum(Asistencia.horas_sesion), 0.0),
        )
        .group_by(Asistencia.prestador_id)
        .all()
    )
    return {int(pid): round(float(total or 0.0), 2) for pid, total in rows}


def get_salidas_pendientes_anteriores(db: Session, hoy: date | None = None) -> list[Asistencia]:
    """Retorna registros sin hora_salida de días anteriores a hoy."""
    ref_day = hoy or date.today()
    return (
        db.query(Asistencia)
        .options(joinedload(Asistencia.prestador))
        .filter(Asistencia.hora_salida.is_(None), Asistencia.fecha < ref_day)
        .order_by(Asistencia.fecha.desc(), Asistencia.hora_entrada.desc())
        .all()
    )


def registrar_asistencia(
    db: Session,
    prestador: Prestador,
    metodo_registro: str,
    similitud: float | None = None,
    ahora: datetime | None = None,
    cooldown_minutes: int | None = None,
    only_weekdays: bool | None = None,
) -> dict[str, Any]:
    """Ejecuta las reglas de negocio de entrada/salida con días hábiles y cooldown.

    Reglas:
    1. El prestador debe estar activo.
    2. Días hábiles (lunes a viernes): si `only_weekdays` está activo y es sábado/domingo,
       no registra asistencia y devuelve `status="non_working_day"`.
    3. Cooldown (por defecto 5 min): evita duplicados o cierres accidentales.
    4. Sin entrada abierta hoy -> registra `hora_entrada`.
    5. Con entrada abierta hoy -> registra `hora_salida` y calcula `horas_sesion`.
    """
    if not prestador.activo:
        return {
            "status": "error",
            "message": f"{prestador.nombre_completo} se encuentra inactivo.",
            "prestador_id": prestador.id,
            "matricula": prestador.matricula,
            "nombre": prestador.nombre,
            "apellidos": prestador.apellidos,
            "nombre_completo": prestador.nombre_completo,
            "ocupacion": prestador.ocupacion,
            "area_asignada": prestador.area_asignada,
        }

    now = ahora or datetime.now()
    hoy = now.date()
    enforce_weekdays = (
        only_weekdays if only_weekdays is not None else settings.only_weekdays
    )

    if enforce_weekdays and not es_dia_habil(now):
        dia = nombre_dia_es(now)
        return {
            "status": "non_working_day",
            "message": (
                f"Hoy es {dia}. El registro de asistencia solo está habilitado "
                "en días hábiles (lunes a viernes)."
            ),
            "prestador_id": prestador.id,
            "matricula": prestador.matricula,
            "nombre": prestador.nombre,
            "apellidos": prestador.apellidos,
            "nombre_completo": prestador.nombre_completo,
            "ocupacion": prestador.ocupacion,
            "area_asignada": prestador.area_asignada,
            "metodo_registro": metodo_registro,
        }

    cooldown = (
        cooldown_minutes if cooldown_minutes is not None else settings.cooldown_minutes
    )

    ultimo_hoy = (
        db.query(Asistencia)
        .filter(
            Asistencia.prestador_id == prestador.id,
            Asistencia.fecha == hoy,
        )
        .order_by(Asistencia.hora_entrada.desc(), Asistencia.id.desc())
        .first()
    )

    if ultimo_hoy is not None and cooldown > 0:
        ultima_marca = ultimo_hoy.hora_salida or ultimo_hoy.hora_entrada
        delta = now - ultima_marca
        cooldown_td = timedelta(minutes=cooldown)
        if timedelta(0) <= delta < cooldown_td:
            restantes = int((cooldown_td - delta).total_seconds())
            horas_hoy = get_horas_hoy(db, prestador.id, hoy)
            horas_acum = get_horas_acumuladas(db, prestador.id, prestador.horas_previas)
            return {
                "status": "cooldown",
                "message": "Registro ya realizado hace un momento",
                "prestador_id": prestador.id,
                "matricula": prestador.matricula,
                "nombre": prestador.nombre,
                "apellidos": prestador.apellidos,
                "nombre_completo": prestador.nombre_completo,
                "ocupacion": prestador.ocupacion,
                "area_asignada": prestador.area_asignada,
                "hora": ultima_marca.strftime("%H:%M:%S"),
                "horas_hoy": horas_hoy,
                "horas_acumuladas": horas_acum,
                "horas_meta": prestador.horas_meta,
                "meta_completada": horas_acum >= prestador.horas_meta,
                "metodo_registro": metodo_registro,
                "similitud": round(similitud, 4) if similitud is not None else None,
                "segundos_restantes": max(1, restantes),
            }

    entrada_abierta = (
        db.query(Asistencia)
        .filter(
            Asistencia.prestador_id == prestador.id,
            Asistencia.fecha == hoy,
            Asistencia.hora_salida.is_(None),
        )
        .order_by(Asistencia.hora_entrada.desc())
        .first()
    )

    if entrada_abierta is None:
        nueva = Asistencia(
            prestador_id=prestador.id,
            fecha=hoy,
            hora_entrada=now,
            hora_salida=None,
            horas_sesion=0.0,
            metodo_registro=metodo_registro,
        )
        db.add(nueva)
        db.commit()
        db.refresh(nueva)

        horas_hoy = get_horas_hoy(db, prestador.id, hoy)
        horas_acum = get_horas_acumuladas(db, prestador.id, prestador.horas_previas)
        hora_str = now.strftime("%H:%M:%S")
        return {
            "status": "entrada",
            "message": f"Entrada registrada: {prestador.nombre_completo} - {hora_str}",
            "prestador_id": prestador.id,
            "matricula": prestador.matricula,
            "nombre": prestador.nombre,
            "apellidos": prestador.apellidos,
            "nombre_completo": prestador.nombre_completo,
            "ocupacion": prestador.ocupacion,
            "area_asignada": prestador.area_asignada,
            "hora": hora_str,
            "horas_sesion": 0.0,
            "horas_hoy": horas_hoy,
            "horas_acumuladas": horas_acum,
            "horas_meta": prestador.horas_meta,
            "meta_completada": horas_acum >= prestador.horas_meta,
            "metodo_registro": metodo_registro,
            "similitud": round(similitud, 4) if similitud is not None else None,
        }

    segundos = max(0.0, (now - entrada_abierta.hora_entrada).total_seconds())
    horas_sesion = round(segundos / 3600.0, 2)
    entrada_abierta.hora_salida = now
    entrada_abierta.horas_sesion = horas_sesion
    db.commit()
    db.refresh(entrada_abierta)

    horas_hoy = get_horas_hoy(db, prestador.id, hoy)
    horas_acum = get_horas_acumuladas(db, prestador.id, prestador.horas_previas)
    hora_str = now.strftime("%H:%M:%S")
    return {
        "status": "salida",
        "message": (
            f"Salida registrada: {prestador.nombre_completo} - "
            f"Horas hoy: {horas_hoy:.2f}"
        ),
        "prestador_id": prestador.id,
        "matricula": prestador.matricula,
        "nombre": prestador.nombre,
        "apellidos": prestador.apellidos,
        "nombre_completo": prestador.nombre_completo,
        "ocupacion": prestador.ocupacion,
        "area_asignada": prestador.area_asignada,
        "hora": hora_str,
        "horas_sesion": horas_sesion,
        "horas_hoy": horas_hoy,
        "horas_acumuladas": horas_acum,
        "horas_meta": prestador.horas_meta,
        "meta_completada": horas_acum >= prestador.horas_meta,
        "metodo_registro": metodo_registro,
        "similitud": round(similitud, 4) if similitud is not None else None,
    }


def registrar_por_id(
    db: Session,
    prestador_id: int,
    metodo_registro: str = "Nombre",
    ahora: datetime | None = None,
    only_weekdays: bool | None = None,
) -> dict[str, Any]:
    """Registra entrada o salida seleccionando a la persona por nombre (respaldo sin cámara)."""
    prestador = db.get(Prestador, prestador_id)
    if prestador is None:
        return {
            "status": "no_match",
            "message": "Persona no encontrada en el registro.",
        }
    return registrar_asistencia(
        db=db,
        prestador=prestador,
        metodo_registro=metodo_registro,
        similitud=None,
        ahora=ahora,
        only_weekdays=only_weekdays,
    )


def registrar_por_pin(
    db: Session,
    matricula: str,
    pin: str,
    ahora: datetime | None = None,
    only_weekdays: bool | None = None,
) -> dict[str, Any]:
    """Valida matrícula y PIN de 4 dígitos y ejecuta el registro de asistencia."""
    prestador = (
        db.query(Prestador)
        .filter(Prestador.matricula == matricula.strip().upper())
        .first()
    )
    if prestador is None:
        return {
            "status": "no_match",
            "message": "Matrícula no encontrada en el padrón.",
        }
    if not prestador.activo:
        return {
            "status": "error",
            "message": "El prestador se encuentra inactivo.",
        }
    if not verify_secret(pin.strip(), prestador.pin_respaldo):
        return {
            "status": "error",
            "message": "PIN incorrecto. Verifica tus 4 dígitos e inténtalo nuevamente.",
        }

    return registrar_asistencia(
        db=db,
        prestador=prestador,
        metodo_registro="PIN",
        similitud=None,
        ahora=ahora,
        only_weekdays=only_weekdays,
    )


def crear_asistencia_manual(
    db: Session,
    prestador: Prestador,
    hora_entrada: datetime,
    hora_salida: datetime | None = None,
    observaciones: str | None = None,
    only_weekdays: bool | None = None,
) -> Asistencia:
    """Permite a la administradora capturar una asistencia manual (ej. fallo de luz/PC)."""
    enforce_weekdays = (
        only_weekdays if only_weekdays is not None else settings.only_weekdays
    )
    if enforce_weekdays and not es_dia_habil(hora_entrada):
        raise ValueError(
            f"La fecha seleccionada ({nombre_dia_es(hora_entrada)}) es fin de semana. "
            "Solo se permiten días hábiles de lunes a viernes."
        )

    horas_sesion = 0.0
    if hora_salida is not None:
        if hora_salida <= hora_entrada:
            raise ValueError("La hora de salida debe ser posterior a la hora de entrada.")
        horas_sesion = round((hora_salida - hora_entrada).total_seconds() / 3600.0, 2)
        if horas_sesion > settings.max_session_hours:
            raise ValueError(
                f"La duración ({horas_sesion:.2f} h) excede el máximo permitido de "
                f"{settings.max_session_hours:.0f} horas por sesión. Revisa las fechas."
            )

    nueva = Asistencia(
        prestador_id=prestador.id,
        fecha=hora_entrada.date(),
        hora_entrada=hora_entrada,
        hora_salida=hora_salida,
        horas_sesion=horas_sesion,
        metodo_registro="Manual",
        observaciones=(observaciones or "").strip() or "Registrado manualmente por administración",
    )
    db.add(nueva)
    db.commit()
    db.refresh(nueva)
    return nueva


def corregir_asistencia(
    db: Session,
    asistencia: Asistencia,
    hora_salida: datetime,
    hora_entrada: datetime | None = None,
    observaciones: str | None = None,
    only_weekdays: bool | None = None,
) -> Asistencia:
    """Permite corregir olvidos de salida o ajustar horas con validación de días hábiles."""
    entrada = hora_entrada or asistencia.hora_entrada
    enforce_weekdays = (
        only_weekdays if only_weekdays is not None else settings.only_weekdays
    )
    if enforce_weekdays and not es_dia_habil(entrada):
        raise ValueError(
            f"La fecha de entrada ({nombre_dia_es(entrada)}) es fin de semana. "
            "Solo se permiten días hábiles de lunes a viernes."
        )
    if hora_salida <= entrada:
        raise ValueError("La hora de salida debe ser posterior a la hora de entrada.")

    horas_sesion = round((hora_salida - entrada).total_seconds() / 3600.0, 2)
    if horas_sesion > settings.max_session_hours:
        raise ValueError(
            f"La duración ({horas_sesion:.2f} h) excede el máximo permitido de "
            f"{settings.max_session_hours:.0f} horas por sesión. Verifica la fecha de salida."
        )

    asistencia.hora_entrada = entrada
    asistencia.hora_salida = hora_salida
    asistencia.fecha = entrada.date()
    asistencia.horas_sesion = horas_sesion
    if observaciones is not None:
        asistencia.observaciones = observaciones.strip() or None
    elif not asistencia.observaciones:
        asistencia.observaciones = "Salida corregida manualmente por administración"

    db.commit()
    db.refresh(asistencia)
    return asistencia

"""Plantilla descargable e importación masiva de prestadores desde Excel (.xlsx)."""

from __future__ import annotations

import io
import re
import unicodedata
from typing import Any

from sqlalchemy.orm import Session

from app.database import _split_nombre_completo
from app.models import OCUPACION_PRACTICAS, OCUPACION_SERVICIO_SOCIAL, Prestador
from app.schemas import _normalize_ocupacion
from app.security import hash_secret
from app.services import default_horas_meta_para_ocupacion, generar_matricula_unica

TEMPLATE_COLUMNS = [
    "matricula",
    "nombre_completo",
    "ocupacion",
    "institucion_educativa",
    "area_asignada",
    "horas_meta",
    "horas_previas",
    "pin_respaldo",
]

HEADER_ALIASES: dict[str, str] = {
    "matricula": "matricula",
    "no_control": "matricula",
    "no_de_control": "matricula",
    "folio": "matricula",
    "clave": "matricula",
    "nombre_completo": "nombre_completo",
    "alumno": "nombre_completo",
    "prestador": "nombre_completo",
    "persona": "nombre_completo",
    "nombre": "nombre",
    "nombres": "nombre",
    "apellidos": "apellidos",
    "apellido": "apellidos",
    "ocupacion": "ocupacion",
    "modalidad": "ocupacion",
    "tipo": "ocupacion",
    "institucion_educativa": "institucion_educativa",
    "institucion": "institucion_educativa",
    "universidad": "institucion_educativa",
    "escuela": "institucion_educativa",
    "area_asignada": "area_asignada",
    "area": "area_asignada",
    "area_del_ayuntamiento": "area_asignada",
    "departamento": "area_asignada",
    "horas_meta": "horas_meta",
    "meta": "horas_meta",
    "horas_previas": "horas_previas",
    "horas_anteriores": "horas_previas",
    "horas_acumuladas_previas": "horas_previas",
    "pin_respaldo": "pin_respaldo",
    "pin": "pin_respaldo",
}


def _normalize_header(raw: Any) -> str:
    if raw is None:
        return ""
    text = str(raw).strip()
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    norm = re.sub(r"[^A-Za-z0-9]+", "_", norm).strip("_").lower()
    return norm


def _clean_cell_str(raw: Any) -> str:
    if raw is None:
        return ""
    if isinstance(raw, float) and raw.is_integer():
        return str(int(raw))
    return " ".join(str(raw).strip().split())


def _parse_float_field(raw: Any, default: float, field_label: str) -> float:
    if raw is None or str(raw).strip() == "":
        return default
    if isinstance(raw, (int, float)):
        val = float(raw)
    else:
        cleaned = str(raw).strip().replace(",", ".")
        try:
            val = float(cleaned)
        except ValueError as exc:
            raise ValueError(f"'{field_label}' debe ser un número válido (recibido: '{raw}').") from exc
    if val < 0 or val > 5000:
        raise ValueError(f"'{field_label}' debe estar entre 0 y 5000.")
    return round(val, 2)


def _parse_int_field(raw: Any, default: int, field_label: str) -> int:
    if raw is None or str(raw).strip() == "":
        return default
    if isinstance(raw, bool):
        raise ValueError(f"'{field_label}' inválido.")
    if isinstance(raw, (int, float)):
        val = int(round(float(raw)))
    else:
        cleaned = str(raw).strip().replace(",", ".")
        try:
            val = int(round(float(cleaned)))
        except ValueError as exc:
            raise ValueError(f"'{field_label}' debe ser un número entero (recibido: '{raw}').") from exc
    if val < 1 or val > 5000:
        raise ValueError(f"'{field_label}' debe estar entre 1 y 5000.")
    return val


def _derive_pin_respaldo(raw_pin: Any, matricula: str) -> str:
    """Valida PIN de 4 dígitos; si viene vacío usa los últimos 4 dígitos de la matrícula o 0000."""
    cleaned = _clean_cell_str(raw_pin)
    if cleaned:
        digits_only = re.sub(r"\D", "", cleaned)
        if len(digits_only) == 4 and len(cleaned) <= 6:
            return digits_only
        if re.fullmatch(r"\d{1,4}", cleaned):
            return cleaned.zfill(4)
        raise ValueError(
            f"'pin_respaldo' debe ser de 4 dígitos numéricos (recibido: '{cleaned}')."
        )

    mat_digits = re.sub(r"\D", "", matricula or "")
    if mat_digits:
        return mat_digits[-4:].zfill(4)
    return "0000"


def build_import_template_excel() -> tuple[bytes, str]:
    """Genera la plantilla .xlsx descargable con fila de ejemplo y hoja de instrucciones."""
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise RuntimeError(
            "Se requiere 'openpyxl' para generar la plantilla Excel."
        ) from exc

    wb = Workbook()

    # Hoja 1: Plantilla de Prestadores
    ws = wb.active
    ws.title = "Plantilla Prestadores"

    header_fill = PatternFill(start_color="7A1E3A", end_color="7A1E3A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=11)
    center_align = Alignment(horizontal="center", vertical="center")
    example_fill = PatternFill(start_color="FDF9EF", end_color="FDF9EF", fill_type="solid")

    ws.append(TEMPLATE_COLUMNS)
    ws.append(
        [
            "S22014821",
            "Ana Sofía Ramírez López",
            OCUPACION_SERVICIO_SOCIAL,
            "Universidad Veracruzana",
            "Tesorería",
            480,
            120.5,
            "4821",
        ]
    )
    ws.append(
        [
            "S22019034",
            "Carlos Eduardo Méndez Ruiz",
            OCUPACION_PRACTICAS,
            "Universidad Veracruzana",
            "Obras Públicas",
            240,
            45.0,
            "",
        ]
    )

    ws.freeze_panes = "A2"
    for col_idx in range(1, len(TEMPLATE_COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = center_align

        for ex_row in (2, 3):
            ws.cell(row=ex_row, column=col_idx).fill = example_fill

        max_len = max(
            len(str(ws.cell(row=r, column=col_idx).value or ""))
            for r in range(1, 4)
        )
        ws.column_dimensions[get_column_letter(col_idx)].width = max(18, max_len + 5)

    # Hoja 2: Instrucciones
    ws_inst = wb.create_sheet(title="Instrucciones")
    ws_inst.append(["Columna", "Obligatoria", "Descripción y valores por defecto"])
    instrucciones = [
        (
            "matricula",
            "Recomendada",
            "Matrícula o folio único. Si la matrícula ya existe, se actualizan sus datos y horas previas SIN borrar su rostro ni asistencias. Si se deja vacía, se genera automáticamente.",
        ),
        (
            "nombre_completo",
            "Sí",
            "Nombre y apellidos completos de la persona (también se aceptan columnas separadas 'nombre' y 'apellidos').",
        ),
        (
            "ocupacion",
            "No (default: Servicio Social)",
            "Escribe 'Servicio Social' o 'Prácticas'. Si se deja vacía se asigna 'Servicio Social'.",
        ),
        (
            "institucion_educativa",
            "No",
            "Nombre de la escuela o universidad (ej. Universidad Veracruzana).",
        ),
        (
            "area_asignada",
            "Sí",
            "Área del Ayuntamiento donde realiza sus actividades (ej. Tesorería, Obras Públicas, Recursos Humanos).",
        ),
        (
            "horas_meta",
            "No (default: 480 / 240)",
            "Horas totales a cumplir. Si viene vacío se asigna 480 para Servicio Social o 240 para Prácticas.",
        ),
        (
            "horas_previas",
            "No (default: 0.0)",
            "Horas ya acumuladas antes de usar este sistema (admite decimales, ej. 120.5).",
        ),
        (
            "pin_respaldo",
            "No (automático)",
            "4 dígitos numéricos. Si viene vacío, el sistema toma los últimos 4 dígitos de la matrícula (o 0000).",
        ),
        (
            "Biometría posterior",
            "Info",
            "Todas las personas nuevas quedarán como 'Pendiente de biometría'. Al llegar al Ayuntamiento solo haz clic en 'Capturar Rostro' en el Padrón.",
        ),
    ]
    for row in instrucciones:
        ws_inst.append(list(row))

    ws_inst.freeze_panes = "A2"
    for col_idx in range(1, 4):
        c = ws_inst.cell(row=1, column=col_idx)
        c.fill = header_fill
        c.font = header_font
        c.alignment = center_align
    ws_inst.column_dimensions["A"].width = 24
    ws_inst.column_dimensions["B"].width = 26
    ws_inst.column_dimensions["C"].width = 85

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue(), "plantilla_importacion_prestadores.xlsx"


def import_prestadores_from_excel(db: Session, file_bytes: bytes) -> dict[str, Any]:
    """Importa prestadores desde un archivo .xlsx de forma tolerante a errores.

    - Ignora filas vacías y limpia espacios extra.
    - Matrícula nueva -> crea prestador activo sin biometría (`face_embedding=None`).
    - Matrícula existente -> actualiza `horas_previas`, `horas_meta`, `area_asignada`,
      `institucion_educativa` y `ocupacion` SIN borrar rostro ni asistencias previas.
    """
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError(
            "Se requiere 'openpyxl' para importar archivos Excel (.xlsx)."
        ) from exc

    if not file_bytes:
        raise ValueError("El archivo Excel está vacío.")

    try:
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        raise ValueError(
            f"No se pudo leer el archivo como Excel (.xlsx) válido: {exc}"
        ) from exc

    # Elegir hoja adecuada
    sheet = None
    for preferred in ("Plantilla Prestadores", "Resumen por Alumno", "Prestadores"):
        if preferred in wb.sheetnames:
            sheet = wb[preferred]
            break
    if sheet is None:
        sheet = wb.active

    all_rows = list(sheet.iter_rows(values_only=True))
    if not all_rows:
        raise ValueError("La hoja de Excel no contiene datos.")

    # Detectar fila de encabezados (busca en las primeras 5 filas por si hay título institucional)
    header_row_idx: int | None = None
    col_map: dict[str, int] = {}
    for idx, row in enumerate(all_rows[:5]):
        candidate_map: dict[str, int] = {}
        for col_i, cell_val in enumerate(row):
            norm = _normalize_header(cell_val)
            canonical = HEADER_ALIASES.get(norm)
            if canonical and canonical not in candidate_map:
                candidate_map[canonical] = col_i
        if ("nombre_completo" in candidate_map or "nombre" in candidate_map) and (
            "area_asignada" in candidate_map or "matricula" in candidate_map
        ):
            header_row_idx = idx
            col_map = candidate_map
            break

    if header_row_idx is None:
        raise ValueError(
            "No se encontraron columnas válidas en el Excel. Descarga la plantilla oficial "
            "(columnas requeridas: nombre_completo y area_asignada; opcionales: matricula, "
            "ocupacion, institucion_educativa, horas_meta, horas_previas, pin_respaldo)."
        )

    creados = 0
    actualizados = 0
    omitidos = 0
    errores: list[dict[str, Any]] = []

    def _get(row: tuple[Any, ...], key: str) -> Any:
        cidx = col_map.get(key)
        if cidx is None or cidx >= len(row):
            return None
        return row[cidx]

    for excel_row_num, row in enumerate(all_rows[header_row_idx + 1 :], start=header_row_idx + 2):
        # Ignorar filas completamente vacías
        if not row or all(_clean_cell_str(v) == "" for v in row):
            omitidos += 1
            continue

        try:
            raw_mat = _clean_cell_str(_get(row, "matricula")).upper()
            raw_full = _clean_cell_str(_get(row, "nombre_completo"))
            raw_nom = _clean_cell_str(_get(row, "nombre"))
            raw_ape = _clean_cell_str(_get(row, "apellidos"))

            if raw_nom and raw_ape:
                nombre = raw_nom
                apellidos = raw_ape
                nombre_completo = f"{nombre} {apellidos}".strip()
            elif raw_full:
                nombre_completo = raw_full
                nombre, apellidos = _split_nombre_completo(raw_full)
            elif raw_nom:
                nombre = raw_nom
                apellidos = ""
                nombre_completo = raw_nom
            else:
                raise ValueError("Falta el nombre de la persona ('nombre_completo').")

            if len(nombre_completo) < 3:
                raise ValueError("El nombre debe tener al menos 3 caracteres.")

            area = _clean_cell_str(_get(row, "area_asignada"))
            if len(area) < 2:
                raise ValueError("Falta el área asignada ('area_asignada').")

            raw_ocup = _clean_cell_str(_get(row, "ocupacion"))
            ocupacion = _normalize_ocupacion(raw_ocup) if raw_ocup else OCUPACION_SERVICIO_SOCIAL

            institucion = _clean_cell_str(_get(row, "institucion_educativa"))
            default_meta = default_horas_meta_para_ocupacion(ocupacion)
            horas_meta = _parse_int_field(_get(row, "horas_meta"), default_meta, "horas_meta")
            horas_previas = _parse_float_field(_get(row, "horas_previas"), 0.0, "horas_previas")

            existente: Prestador | None = None
            if raw_mat:
                existente = (
                    db.query(Prestador).filter(Prestador.matricula == raw_mat).first()
                )

            if existente is not None:
                # Actualizar datos sin tocar face_embedding ni asistencias previas
                existente.horas_previas = horas_previas
                existente.horas_meta = horas_meta
                existente.area_asignada = area
                if institucion:
                    existente.institucion_educativa = institucion
                if raw_ocup:
                    existente.ocupacion = ocupacion
                if nombre_completo:
                    existente.nombre = nombre
                    existente.apellidos = apellidos
                    existente.nombre_completo = nombre_completo
                db.flush()
                actualizados += 1
            else:
                matricula = raw_mat or generar_matricula_unica(db, ocupacion)
                pin_plain = _derive_pin_respaldo(_get(row, "pin_respaldo"), matricula)
                nuevo = Prestador(
                    matricula=matricula,
                    nombre=nombre,
                    apellidos=apellidos,
                    nombre_completo=nombre_completo,
                    ocupacion=ocupacion,
                    institucion_educativa=institucion,
                    area_asignada=area,
                    horas_meta=horas_meta,
                    horas_previas=horas_previas,
                    face_embedding=None,
                    pin_respaldo=hash_secret(pin_plain),
                    activo=True,
                )
                db.add(nuevo)
                db.flush()
                creados += 1
        except ValueError as exc:
            errores.append({"fila": excel_row_num, "motivo": str(exc)})
        except Exception as exc:
            errores.append({"fila": excel_row_num, "motivo": f"Error inesperado: {exc}"})

    db.commit()

    return {
        "creados": creados,
        "actualizados": actualizados,
        "omitidos": omitidos,
        "errores": errores,
        "total_procesados": creados + actualizados,
        "message": (
            f"Importación completada: {creados} nuevo(s), {actualizados} actualizado(s)"
            + (f", {len(errores)} fila(s) con error." if errores else ".")
        ),
    }

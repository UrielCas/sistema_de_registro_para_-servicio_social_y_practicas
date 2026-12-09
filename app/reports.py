"""Generación de reportes Excel (.xlsx) completos e individuales con pandas y openpyxl."""

from __future__ import annotations

import io
import re
import unicodedata
from datetime import date, datetime

from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.models import OCUPACION_PRACTICAS, OCUPACION_SERVICIO_SOCIAL, Asistencia, Prestador
from app.services import get_horas_map, nombre_dia_es


def _slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^A-Za-z0-9]+", "_", norm).strip("_").lower()
    return slug[:50] or "prestador"


def _apply_prestador_filters(query, area: str | None, ocupacion: str | None, q: str | None):
    if area and area.strip():
        query = query.filter(Prestador.area_asignada == area.strip())
    if ocupacion and ocupacion.strip():
        query = query.filter(Prestador.ocupacion == ocupacion.strip())
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Prestador.nombre.ilike(term),
                Prestador.apellidos.ilike(term),
                Prestador.nombre_completo.ilike(term),
                Prestador.matricula.ilike(term),
                Prestador.area_asignada.ilike(term),
                Prestador.institucion_educativa.ilike(term),
            )
        )
    return query


def _style_sheet(ws, header_fill, header_font, center_align) -> None:
    from openpyxl.utils import get_column_letter

    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    for col_idx, col_cells in enumerate(ws.columns, start=1):
        header_cell = col_cells[0]
        header_cell.fill = header_fill
        header_cell.font = header_font
        header_cell.alignment = center_align

        max_len = 0
        for cell in col_cells:
            val_str = str(cell.value) if cell.value is not None else ""
            if len(val_str) > max_len:
                max_len = len(val_str)
        ws.column_dimensions[get_column_letter(col_idx)].width = min(
            42, max(14, max_len + 4)
        )


def build_individual_excel(
    db: Session,
    prestador: Prestador,
    fecha_inicio: date | None = None,
    fecha_fin: date | None = None,
) -> tuple[bytes, str]:
    """Genera un archivo Excel individual con el conteo de horas y detalle de una persona."""
    try:
        import pandas as pd
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as exc:
        raise RuntimeError(
            "Para exportar a Excel se requieren 'pandas' y 'openpyxl'. "
            "Instálalos con: pip install pandas openpyxl"
        ) from exc

    asist_q = db.query(Asistencia).filter(Asistencia.prestador_id == prestador.id)
    if fecha_inicio is not None:
        asist_q = asist_q.filter(Asistencia.fecha >= fecha_inicio)
    if fecha_fin is not None:
        asist_q = asist_q.filter(Asistencia.fecha <= fecha_fin)

    asistencias = asist_q.order_by(
        Asistencia.fecha.asc(), Asistencia.hora_entrada.asc()
    ).all()

    horas_totales_map = get_horas_map(db)
    horas_previas = round(float(prestador.horas_previas or 0.0), 2)
    horas_sistema = round(horas_totales_map.get(prestador.id, 0.0), 2)
    total_acumulado = round(horas_previas + horas_sistema, 2)
    horas_restantes = round(max(0.0, float(prestador.horas_meta) - total_acumulado), 2)
    avance_pct = (
        round(min(100.0, (total_acumulado / prestador.horas_meta) * 100.0), 2)
        if prestador.horas_meta > 0
        else 0.0
    )
    estado = (
        "Completado"
        if total_acumulado >= prestador.horas_meta
        else ("Activo" if prestador.activo else "Inactivo")
    )

    dias_asistidos = len({a.fecha for a in asistencias})
    salidas_pendientes = sum(1 for a in asistencias if a.hora_salida is None)
    horas_periodo = round(sum(float(a.horas_sesion or 0.0) for a in asistencias), 2)

    resumen_rows = [
        {"Campo": "Nombre(s)", "Valor": prestador.nombre or prestador.nombre_completo},
        {"Campo": "Apellidos", "Valor": prestador.apellidos or ""},
        {"Campo": "Nombre Completo", "Valor": prestador.nombre_completo},
        {"Campo": "Ocupación", "Valor": prestador.ocupacion},
        {"Campo": "Área del Ayuntamiento", "Valor": prestador.area_asignada},
        {"Campo": "Matrícula / Folio", "Valor": prestador.matricula},
        {"Campo": "Institución Educativa", "Valor": prestador.institucion_educativa or "—"},
        {"Campo": "Estado", "Valor": estado},
        {"Campo": "Días Asistidos (Periodo)", "Valor": dias_asistidos},
        {"Campo": "Salidas Pendientes", "Valor": salidas_pendientes},
        {"Campo": "Horas en Periodo Filtrado", "Valor": horas_periodo},
        {"Campo": "Horas Previas", "Valor": horas_previas},
        {"Campo": "Horas Registradas en Sistema", "Valor": horas_sistema},
        {"Campo": "TOTAL HORAS ACUMULADAS", "Valor": total_acumulado},
        {"Campo": "Horas Meta", "Valor": prestador.horas_meta},
        {"Campo": "Horas Restantes", "Valor": horas_restantes},
        {"Campo": "Porcentaje de Avance (%)", "Valor": avance_pct},
        {"Campo": "Fecha de Emisión", "Valor": datetime.now().strftime("%Y-%m-%d %H:%M")},
    ]

    detalle_cols = [
        "Fecha",
        "Día",
        "Hora Entrada",
        "Hora Salida",
        "Horas Sesión",
        "Método Registro",
        "Observaciones",
    ]
    detalle_rows = [
        {
            "Fecha": a.fecha.strftime("%Y-%m-%d"),
            "Día": nombre_dia_es(a.fecha),
            "Hora Entrada": a.hora_entrada.strftime("%H:%M:%S"),
            "Hora Salida": a.hora_salida.strftime("%H:%M:%S") if a.hora_salida else "SIN SALIDA",
            "Horas Sesión": round(float(a.horas_sesion or 0.0), 2),
            "Método Registro": a.metodo_registro,
            "Observaciones": a.observaciones or "",
        }
        for a in asistencias
    ]
    if detalle_rows:
        detalle_rows.append(
            {
                "Fecha": "TOTAL PERIODO",
                "Día": f"{dias_asistidos} días",
                "Hora Entrada": "",
                "Hora Salida": "",
                "Horas Sesión": horas_periodo,
                "Método Registro": "",
                "Observaciones": f"Total acumulado con previas: {total_acumulado:.2f} / {prestador.horas_meta} h",
            }
        )

    df_resumen = pd.DataFrame(resumen_rows, columns=["Campo", "Valor"])
    df_detalle = pd.DataFrame(detalle_rows, columns=detalle_cols)

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df_resumen.to_excel(writer, sheet_name="Resumen Individual", index=False)
        df_detalle.to_excel(writer, sheet_name="Historial de Asistencias", index=False)

        header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        center_align = Alignment(horizontal="center", vertical="center")
        highlight_fill = PatternFill(start_color="E0F2FE", end_color="E0F2FE", fill_type="solid")
        bold_font = Font(bold=True, size=11)

        ws_res = writer.sheets["Resumen Individual"]
        _style_sheet(ws_res, header_fill, header_font, center_align)
        for row_cells in ws_res.iter_rows(min_row=2, max_row=ws_res.max_row):
            if str(row_cells[0].value) == "TOTAL HORAS ACUMULADAS":
                for c in row_cells:
                    c.fill = highlight_fill
                    c.font = bold_font

        ws_det = writer.sheets["Historial de Asistencias"]
        _style_sheet(ws_det, header_fill, header_font, center_align)
        if detalle_rows:
            for c in ws_det[ws_det.max_row]:
                c.fill = highlight_fill
                c.font = bold_font

    stamp = datetime.now().strftime("%Y%m%d")
    slug = _slugify(prestador.nombre_completo)
    filename = f"horas_{slug}_{stamp}.xlsx"
    return buffer.getvalue(), filename


def build_attendance_excel(
    db: Session,
    fecha_inicio: date | None = None,
    fecha_fin: date | None = None,
    area: str | None = None,
    ocupacion: str | None = None,
    matricula: str | None = None,
    q: str | None = None,
    prestador_id: int | None = None,
) -> tuple[bytes, str]:
    """Genera un libro Excel en memoria con:
    - 'Resumen por Alumno' (con Nombre, Apellidos, Ocupación, Área, Horas y Avance)
    - 'Detalle Diario' (incluyendo día de la semana)
    - 'Resumen por Área' (estadísticas por área del Ayuntamiento)

    Si `prestador_id` es proporcionado, delega a `build_individual_excel`.
    """
    if prestador_id is not None:
        prestador = db.get(Prestador, prestador_id)
        if prestador is None:
            raise ValueError("Persona no encontrada para generar su reporte individual.")
        return build_individual_excel(
            db=db,
            prestador=prestador,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
        )

    try:
        import pandas as pd
        from openpyxl.styles import Alignment, Font, PatternFill
    except ImportError as exc:
        raise RuntimeError(
            "Para exportar a Excel se requieren 'pandas' y 'openpyxl'. "
            "Instálalos con: pip install pandas openpyxl"
        ) from exc

    search_term = q if (q and q.strip()) else matricula

    # 1. Consultar asistencias filtradas
    asist_q = (
        db.query(Asistencia)
        .join(Prestador, Asistencia.prestador_id == Prestador.id)
        .options(joinedload(Asistencia.prestador))
    )
    if fecha_inicio is not None:
        asist_q = asist_q.filter(Asistencia.fecha >= fecha_inicio)
    if fecha_fin is not None:
        asist_q = asist_q.filter(Asistencia.fecha <= fecha_fin)
    asist_q = _apply_prestador_filters(asist_q, area=area, ocupacion=ocupacion, q=search_term)

    asistencias = asist_q.order_by(
        Asistencia.fecha.desc(), Asistencia.hora_entrada.desc()
    ).all()

    # 2. Consultar prestadores para el resumen
    prest_q = _apply_prestador_filters(
        db.query(Prestador), area=area, ocupacion=ocupacion, q=search_term
    )
    prestadores = prest_q.order_by(
        Prestador.area_asignada.asc(), Prestador.nombre_completo.asc()
    ).all()

    horas_totales_map = get_horas_map(db)

    periodo_horas: dict[int, float] = {}
    periodo_dias: dict[int, set[date]] = {}
    periodo_abiertas: dict[int, int] = {}

    detalle_rows: list[dict] = []
    for a in asistencias:
        p = a.prestador
        pid = a.prestador_id
        periodo_horas[pid] = round(periodo_horas.get(pid, 0.0) + float(a.horas_sesion or 0.0), 2)
        periodo_dias.setdefault(pid, set()).add(a.fecha)
        if a.hora_salida is None:
            periodo_abiertas[pid] = periodo_abiertas.get(pid, 0) + 1

        detalle_rows.append(
            {
                "Fecha": a.fecha.strftime("%Y-%m-%d"),
                "Día": nombre_dia_es(a.fecha),
                "Matrícula": p.matricula,
                "Nombre": p.nombre or p.nombre_completo,
                "Apellidos": p.apellidos or "",
                "Nombre Completo": p.nombre_completo,
                "Ocupación": p.ocupacion,
                "Área Asignada": p.area_asignada,
                "Institución Educativa": p.institucion_educativa or "",
                "Hora Entrada": a.hora_entrada.strftime("%H:%M:%S"),
                "Hora Salida": a.hora_salida.strftime("%H:%M:%S") if a.hora_salida else "SIN SALIDA",
                "Horas Sesión": round(float(a.horas_sesion or 0.0), 2),
                "Método Registro": a.metodo_registro,
                "Observaciones": a.observaciones or "",
            }
        )

    resumen_rows: list[dict] = []
    area_stats: dict[str, dict[str, float | int]] = {}

    for p in prestadores:
        horas_periodo = round(periodo_horas.get(p.id, 0.0), 2)
        horas_previas = round(float(p.horas_previas or 0.0), 2)
        horas_sistema = round(horas_totales_map.get(p.id, 0.0), 2)
        total_acumulado = round(horas_previas + horas_sistema, 2)
        horas_restantes = round(max(0.0, float(p.horas_meta) - total_acumulado), 2)
        avance_pct = (
            round(min(100.0, (total_acumulado / p.horas_meta) * 100.0), 2)
            if p.horas_meta > 0
            else 0.0
        )
        completado = total_acumulado >= p.horas_meta
        estado = "Completado" if completado else ("Activo" if p.activo else "Inactivo")

        resumen_rows.append(
            {
                "Matrícula": p.matricula,
                "Nombre": p.nombre or p.nombre_completo,
                "Apellidos": p.apellidos or "",
                "Nombre Completo": p.nombre_completo,
                "Ocupación": p.ocupacion,
                "Área Asignada": p.area_asignada,
                "Institución Educativa": p.institucion_educativa or "",
                "Días Asistidos (Periodo)": len(periodo_dias.get(p.id, set())),
                "Salidas Pendientes": periodo_abiertas.get(p.id, 0),
                "Horas en Periodo": horas_periodo,
                "Horas Previas": horas_previas,
                "Horas en Sistema": horas_sistema,
                "Total Acumulado": total_acumulado,
                "Horas Meta": p.horas_meta,
                "Horas Restantes": horas_restantes,
                "% Avance": avance_pct,
                "Estado": estado,
            }
        )

        st = area_stats.setdefault(
            p.area_asignada,
            {
                "total": 0,
                "ss": 0,
                "practicas": 0,
                "activos": 0,
                "completados": 0,
                "horas_acum": 0.0,
            },
        )
        st["total"] += 1
        if p.ocupacion == OCUPACION_PRACTICAS:
            st["practicas"] += 1
        else:
            st["ss"] += 1
        if p.activo:
            st["activos"] += 1
        if completado:
            st["completados"] += 1
        st["horas_acum"] = round(float(st["horas_acum"]) + total_acumulado, 2)

    area_rows = [
        {
            "Área del Ayuntamiento": area_name,
            "Total Personas": int(st["total"]),
            "Activos": int(st["activos"]),
            OCUPACION_SERVICIO_SOCIAL: int(st["ss"]),
            OCUPACION_PRACTICAS: int(st["practicas"]),
            "Metas Completadas": int(st["completados"]),
            "Horas Acumuladas Totales": round(float(st["horas_acum"]), 2),
        }
        for area_name, st in sorted(area_stats.items(), key=lambda item: item[0].lower())
    ]

    resumen_cols = [
        "Matrícula",
        "Nombre",
        "Apellidos",
        "Nombre Completo",
        "Ocupación",
        "Área Asignada",
        "Institución Educativa",
        "Días Asistidos (Periodo)",
        "Salidas Pendientes",
        "Horas en Periodo",
        "Horas Previas",
        "Horas en Sistema",
        "Total Acumulado",
        "Horas Meta",
        "Horas Restantes",
        "% Avance",
        "Estado",
    ]
    detalle_cols = [
        "Fecha",
        "Día",
        "Matrícula",
        "Nombre",
        "Apellidos",
        "Nombre Completo",
        "Ocupación",
        "Área Asignada",
        "Institución Educativa",
        "Hora Entrada",
        "Hora Salida",
        "Horas Sesión",
        "Método Registro",
        "Observaciones",
    ]
    area_cols = [
        "Área del Ayuntamiento",
        "Total Personas",
        "Activos",
        OCUPACION_SERVICIO_SOCIAL,
        OCUPACION_PRACTICAS,
        "Metas Completadas",
        "Horas Acumuladas Totales",
    ]

    df_resumen = pd.DataFrame(resumen_rows, columns=resumen_cols)
    df_detalle = pd.DataFrame(detalle_rows, columns=detalle_cols)
    df_areas = pd.DataFrame(area_rows, columns=area_cols)

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        df_resumen.to_excel(writer, sheet_name="Resumen por Alumno", index=False)
        df_detalle.to_excel(writer, sheet_name="Detalle Diario", index=False)
        df_areas.to_excel(writer, sheet_name="Resumen por Área", index=False)

        header_fill = PatternFill(start_color="1E3A5F", end_color="1E3A5F", fill_type="solid")
        header_font = Font(color="FFFFFF", bold=True, size=11)
        center_align = Alignment(horizontal="center", vertical="center")

        for sheet_name in ("Resumen por Alumno", "Detalle Diario", "Resumen por Área"):
            _style_sheet(writer.sheets[sheet_name], header_fill, header_font, center_align)

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    suffix = f"_{_slugify(area)}" if area and area.strip() else ""
    filename = f"base_datos_asistencia{suffix}_{stamp}.xlsx"
    return buffer.getvalue(), filename

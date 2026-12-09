"""Pruebas completas: acceso sin login, días hábiles, alta rápida, registro por nombre, Excel e integridad."""

from __future__ import annotations

import io
import os
import sqlite3
from datetime import datetime

import numpy as np
import openpyxl
import pytest

# Configurar base de datos en memoria antes de importar la app
os.environ["DATABASE_PATH"] = ":memory:"
os.environ["COOLDOWN_MINUTES"] = "5"
os.environ["ADMIN_AUTH_ENABLED"] = "false"
os.environ["ONLY_WEEKDAYS"] = "true"

from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, build_engine, engine, ensure_schema_migrations
from app.face_engine import (
    DetectedFaceInfo,
    average_embeddings,
    deserialize_embedding,
    face_engine,
    serialize_embedding,
)
from app.main import app
from app.models import Asistencia, Prestador
from app.services import (
    corregir_asistencia,
    crear_asistencia_manual,
    ensure_default_admin,
    registrar_asistencia,
    registrar_por_id,
)


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    face_engine.invalidate_cache()
    db = SessionLocal()
    try:
        ensure_default_admin(db)
    finally:
        db.close()
    yield
    face_engine.invalidate_cache()


def test_health_and_no_login_admin_access():
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        data = r_health.json()
        assert data["status"] == "ok"
        assert data["admin_auth_enabled"] is False
        assert data["only_weekdays"] is True
        assert "face_engine" in data

        # Kiosco debe mostrar botón Registro, Registrar con Nombre y activos de Poza Rica
        r_kiosk = client.get("/")
        assert r_kiosk.status_code == 200
        assert "Registrar con Nombre" in r_kiosk.text
        assert "/static/css/tailwind.min.css" in r_kiosk.text
        assert "/static/img/logo_poza_rica.png" in r_kiosk.text
        assert "/static/img/flor_poza_rica.png" in r_kiosk.text
        assert "Gobierno de Poza Rica" in r_kiosk.text
        assert "cdn.tailwindcss.com" not in r_kiosk.text

        # Verificar que los 3 gráficos oficiales se sirven correctamente
        for asset in ("logo_poza_rica.png", "footer_poza_rica.png", "flor_poza_rica.png"):
            r_img = client.get(f"/static/img/{asset}")
            assert r_img.status_code == 200
            assert len(r_img.content) > 1000

        # /admin debe abrir directamente sin login
        r_admin = client.get("/admin", follow_redirects=False)
        assert r_admin.status_code == 200
        assert "Descargar Excel Completo" in r_admin.text

        # /admin/login redirige directo al panel
        r_login = client.get("/admin/login", follow_redirects=False)
        assert r_login.status_code == 302
        assert r_login.headers["location"] == "/admin"

        # API admin accesible sin token
        r_dash = client.get("/api/admin/dashboard")
        assert r_dash.status_code == 200
        dash = r_dash.json()
        assert "salidas_pendientes_anteriores_count" in dash
        assert "areas_catalogo" in dash


def test_weekdays_only_business_rules_and_cooldown():
    with TestClient(app) as client:
        resp = client.post(
            "/api/admin/prestadores",
            json={
                "nombre": "Luis Ángel",
                "apellidos": "Torres Cruz",
                "ocupacion": "Servicio Social",
                "area_asignada": "Tesorería",
                "horas_previas": 100.0,
                "permitir_sin_rostro": True,
            },
        )
        assert resp.status_code == 201
        pid = resp.json()["id"]

        db = SessionLocal()
        try:
            prestador = db.get(Prestador, pid)
            assert prestador is not None

            # Sábado 2026-12-05 -> rechazado
            r_sat = registrar_asistencia(
                db=db,
                prestador=prestador,
                metodo_registro="Facial",
                ahora=datetime(2026, 12, 5, 9, 0, 0),
            )
            assert r_sat["status"] == "non_working_day"

            # Domingo 2026-12-06 -> rechazado
            r_sun = registrar_por_id(
                db=db,
                prestador_id=pid,
                metodo_registro="Nombre",
                ahora=datetime(2026, 12, 6, 10, 0, 0),
            )
            assert r_sun["status"] == "non_working_day"

            # Lunes 2026-12-07 09:00 -> entrada válida
            r_mon_in = registrar_por_id(
                db=db,
                prestador_id=pid,
                metodo_registro="Nombre",
                ahora=datetime(2026, 12, 7, 9, 0, 0),
            )
            assert r_mon_in["status"] == "entrada"
            assert r_mon_in["metodo_registro"] == "Nombre"

            # 2 minutos después -> cooldown
            r_cool = registrar_por_id(
                db=db,
                prestador_id=pid,
                metodo_registro="Nombre",
                ahora=datetime(2026, 12, 7, 9, 2, 0),
            )
            assert r_cool["status"] == "cooldown"

            # Lunes 13:00 -> salida con 4.0 horas
            r_mon_out = registrar_asistencia(
                db=db,
                prestador=prestador,
                metodo_registro="Facial",
                ahora=datetime(2026, 12, 7, 13, 0, 0),
            )
            assert r_mon_out["status"] == "salida"
            assert r_mon_out["horas_sesion"] == pytest.approx(4.0, abs=0.01)
            assert r_mon_out["horas_acumuladas"] == pytest.approx(104.0, abs=0.01)

            # Manual en fin de semana debe lanzar ValueError
            with pytest.raises(ValueError, match="fin de semana"):
                crear_asistencia_manual(
                    db=db,
                    prestador=prestador,
                    hora_entrada=datetime(2026, 12, 6, 9, 0, 0),
                    hora_salida=datetime(2026, 12, 6, 13, 0, 0),
                )

            # Manual con duración absurda (> 14h) debe lanzar ValueError
            with pytest.raises(ValueError, match="máximo permitido"):
                crear_asistencia_manual(
                    db=db,
                    prestador=prestador,
                    hora_entrada=datetime(2026, 12, 8, 8, 0, 0),
                    hora_salida=datetime(2026, 12, 9, 8, 0, 0),
                )
        finally:
            db.close()


def test_quick_register_duplicate_face_and_edit_reenroll():
    with TestClient(app) as client:
        rng = np.random.default_rng(42)
        face_a = rng.normal(size=512).astype(np.float32)
        face_b = rng.normal(size=512).astype(np.float32)

        # Simular rostro nuevo detectado en Kiosco
        sid_a = face_engine.enrollment_store.create_session_from_embedding(face_a)

        r_quick = client.post(
            "/api/kiosk/quick-register",
            json={
                "nombre": "Ana Sofía",
                "apellidos": "Ramírez López",
                "ocupacion": "Prácticas",
                "area_asignada": "Obras Públicas",
                "enrollment_session_id": sid_a,
                "registrar_entrada_inmediata": False,
            },
        )
        assert r_quick.status_code == 201
        created = r_quick.json()["prestador"]
        assert created["nombre"] == "Ana Sofía"
        assert created["apellidos"] == "Ramírez López"
        assert created["nombre_completo"] == "Ana Sofía Ramírez López"
        assert created["ocupacion"] == "Prácticas"
        assert created["horas_meta"] == 240
        assert created["matricula"].startswith("PR-")
        assert created["tiene_biometria"] is True

        # Intentar registrar el MISMO rostro con otro nombre -> 409 Conflict
        sid_dup = face_engine.enrollment_store.create_session_from_embedding(
            face_a + rng.normal(scale=0.01, size=512).astype(np.float32)
        )
        r_dup = client.post(
            "/api/kiosk/quick-register",
            json={
                "nombre": "Otra",
                "apellidos": "Persona",
                "ocupacion": "Servicio Social",
                "area_asignada": "Catastro",
                "enrollment_session_id": sid_dup,
                "registrar_entrada_inmediata": False,
            },
        )
        assert r_dup.status_code == 409

        # Alta sin rostro y luego agregar rostro desde Editar (re-enrolamiento)
        r_no_face = client.post(
            "/api/admin/prestadores",
            json={
                "nombre": "Pedro",
                "apellidos": "Martínez",
                "ocupacion": "Servicio Social",
                "area_asignada": "Catastro",
                "permitir_sin_rostro": True,
            },
        )
        assert r_no_face.status_code == 201
        pedro_id = r_no_face.json()["id"]
        assert r_no_face.json()["tiene_biometria"] is False

        sid_edit = None
        for _ in range(3):
            noisy = face_b + rng.normal(scale=0.015, size=512).astype(np.float32)
            sid_edit, cnt, err = face_engine.enrollment_store.add_sample(sid_edit, noisy)
            assert err is None
        assert cnt == 3

        r_upd = client.put(
            f"/api/admin/prestadores/{pedro_id}",
            json={"enrollment_session_id": sid_edit, "area_asignada": "Registro Civil"},
        )
        assert r_upd.status_code == 200
        assert r_upd.json()["tiene_biometria"] is True
        assert r_upd.json()["area_asignada"] == "Registro Civil"


def test_search_manual_crud_individual_excel_full_excel_and_backup():
    with TestClient(app) as client:
        # Crear dos personas en diferentes áreas y ocupaciones
        p1 = client.post(
            "/api/admin/prestadores",
            json={
                "nombre": "María Fernanda",
                "apellidos": "Gómez Ruiz",
                "ocupacion": "Servicio Social",
                "area_asignada": "Tesorería",
                "horas_meta": 480,
                "horas_previas": 50.5,
                "permitir_sin_rostro": True,
            },
        ).json()
        p2 = client.post(
            "/api/admin/prestadores",
            json={
                "nombre": "Jorge",
                "apellidos": "Pérez Díaz",
                "ocupacion": "Prácticas",
                "area_asignada": "Obras Públicas",
                "horas_meta": 240,
                "permitir_sin_rostro": True,
            },
        ).json()

        # Buscar por nombre y área desde Kiosco
        r_search = client.get("/api/kiosk/search-prestadores", params={"q": "María", "area": "Tesorería"})
        assert r_search.status_code == 200
        assert len(r_search.json()["items"]) == 1
        assert r_search.json()["items"][0]["id"] == p1["id"]

        # Registrar asistencia manual en lunes (día hábil)
        r_m1 = client.post(
            "/api/admin/asistencias",
            json={
                "prestador_id": p1["id"],
                "hora_entrada": "2026-12-07T09:00:00",
                "hora_salida": "2026-12-07T13:30:00",
                "observaciones": "Turno matutino",
            },
        )
        assert r_m1.status_code == 201
        asist1 = r_m1.json()
        assert asist1["horas_sesion"] == pytest.approx(4.5, abs=0.01)
        assert asist1["dia_semana"] == "Lunes"
        assert asist1["horas_acumuladas_prestador"] == pytest.approx(55.0, abs=0.01)

        # Crear y luego eliminar una asistencia errónea
        r_m2 = client.post(
            "/api/admin/asistencias",
            json={
                "prestador_id": p2["id"],
                "hora_entrada": "2026-12-08T10:00:00",
                "hora_salida": "2026-12-08T14:00:00",
            },
        )
        assert r_m2.status_code == 201
        r_del = client.delete(f"/api/admin/asistencias/{r_m2.json()['id']}")
        assert r_del.status_code == 200

        # Detalle individual (para hoja imprimible / PDF con firmas)
        r_det = client.get(f"/api/admin/prestadores/{p1['id']}/detalle")
        assert r_det.status_code == 200
        det = r_det.json()
        assert det["prestador"]["nombre_completo"] == "María Fernanda Gómez Ruiz"
        assert len(det["asistencias"]) == 1

        # Descarga individual en Excel por persona
        r_ind = client.get(f"/api/admin/prestadores/{p1['id']}/excel")
        assert r_ind.status_code == 200
        assert "horas_maria_fernanda_gomez_ruiz" in r_ind.headers["content-disposition"]
        wb_ind = openpyxl.load_workbook(io.BytesIO(r_ind.content))
        assert "Resumen Individual" in wb_ind.sheetnames
        assert "Historial de Asistencias" in wb_ind.sheetnames
        ws_ind = wb_ind["Resumen Individual"]
        kv = {ws_ind.cell(r, 1).value: ws_ind.cell(r, 2).value for r in range(2, ws_ind.max_row + 1)}
        assert kv["Ocupación"] == "Servicio Social"
        assert kv["Área del Ayuntamiento"] == "Tesorería"
        assert kv["TOTAL HORAS ACUMULADAS"] == pytest.approx(55.0, abs=0.01)
        assert kv["Horas Restantes"] == pytest.approx(425.0, abs=0.01)

        # Descarga general en Excel filtrando por NOMBRE (bug corregido)
        r_filt = client.get("/api/admin/reportes/excel", params={"q": "María Fernanda"})
        assert r_filt.status_code == 200
        wb_filt = openpyxl.load_workbook(io.BytesIO(r_filt.content))
        assert "Resumen por Alumno" in wb_filt.sheetnames
        assert "Detalle Diario" in wb_filt.sheetnames
        assert "Resumen por Área" in wb_filt.sheetnames
        ws_res = wb_filt["Resumen por Alumno"]
        assert ws_res.max_row == 2  # Header + 1 persona

        # Descarga general sin filtros -> debe incluir ambas áreas en Resumen por Área
        r_all = client.get("/api/admin/reportes/excel")
        assert r_all.status_code == 200
        wb_all = openpyxl.load_workbook(io.BytesIO(r_all.content))
        ws_areas = wb_all["Resumen por Área"]
        areas_in_excel = [ws_areas.cell(r, 1).value for r in range(2, ws_areas.max_row + 1)]
        assert "Tesorería" in areas_in_excel
        assert "Obras Públicas" in areas_in_excel

        # Respaldo seguro de SQLite (.db)
        r_bak = client.get("/api/admin/backup/db")
        assert r_bak.status_code == 200
        assert r_bak.content.startswith(b"SQLite format 3\x00")


def test_sqlite_migration_preserves_existing_records(tmp_path):
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(db_file)
    conn.execute(
        """
        CREATE TABLE prestadores (
            id INTEGER PRIMARY KEY,
            matricula VARCHAR(64) UNIQUE NOT NULL,
            nombre_completo VARCHAR(180) NOT NULL,
            institucion_educativa VARCHAR(180) NOT NULL,
            area_asignada VARCHAR(140) NOT NULL,
            horas_meta INTEGER NOT NULL DEFAULT 480,
            face_embedding BLOB,
            pin_respaldo VARCHAR(256) NOT NULL,
            activo BOOLEAN NOT NULL DEFAULT 1,
            fecha_registro DATETIME NOT NULL
        )
        """
    )
    conn.execute(
        """
        INSERT INTO prestadores (matricula, nombre_completo, institucion_educativa, area_asignada, horas_meta, pin_respaldo, activo, fecha_registro)
        VALUES ('LEGACY01', 'Carlos Méndez García', 'ITESM', 'Sistemas', 480, 'hash', 1, '2026-01-01 09:00:00')
        """
    )
    conn.commit()
    conn.close()

    legacy_engine = build_engine(f"sqlite:///{db_file.as_posix()}")
    try:
        applied = ensure_schema_migrations(legacy_engine)
        assert "prestadores.horas_previas" in applied
        assert "prestadores.nombre" in applied
        assert "prestadores.apellidos" in applied
        assert "prestadores.ocupacion" in applied
        # Ejecutar de nuevo debe ser idempotente
        assert ensure_schema_migrations(legacy_engine) == []
    finally:
        legacy_engine.dispose()

    conn = sqlite3.connect(db_file)
    row = conn.execute(
        "SELECT matricula, nombre, apellidos, ocupacion, horas_previas FROM prestadores WHERE matricula = 'LEGACY01'"
    ).fetchone()
    conn.close()
    assert row == ("LEGACY01", "Carlos", "Méndez García", "Servicio Social", 0.0)


def test_embedding_math_cached_matching_and_liveness():
    rng = np.random.default_rng(7)
    v1 = rng.normal(size=512).astype(np.float32)
    v2 = v1 + rng.normal(scale=0.01, size=512).astype(np.float32)
    v3 = v1 + rng.normal(scale=0.01, size=512).astype(np.float32)

    avg = average_embeddings([v1, v2, v3])
    blob = serialize_embedding(avg)
    restored = deserialize_embedding(blob)
    assert restored.shape == (512,)
    assert float(np.dot(avg, restored)) > 0.9999

    # Verificar comparación vectorizada en caché
    face_engine.invalidate_cache()
    calls = {"count": 0}

    def loader():
        calls["count"] += 1
        return [(10, blob)]

    mid1, sim1 = face_engine.match_embedding_cached(v1, loader)
    mid2, sim2 = face_engine.match_embedding_cached(v2, loader)
    assert mid1 == 10 and sim1 > 0.9
    assert mid2 == 10 and sim2 > 0.9
    assert calls["count"] == 1  # Debe reutilizar caché en la segunda llamada

    # Secuencia estática (foto inmóvil) debe fallar prueba de vida
    bbox = np.array([100.0, 100.0, 300.0, 340.0], dtype=np.float32)
    kps = np.array(
        [[150, 180], [250, 180], [200, 225], [165, 275], [235, 275]], dtype=np.float32
    )
    eye = np.full((20, 48), 0.5, dtype=np.float32)
    static_seq = [
        DetectedFaceInfo(embedding=avg, bbox=bbox, kps=kps.copy(), det_score=0.95, sharpness=80.0, eye_patch=eye.copy())
        for _ in range(3)
    ]
    live_ok, _msg, _metrics = face_engine.evaluate_liveness_sequence(static_seq)
    assert live_ok is False

    # Secuencia con movimiento sutil natural y cambio ocular debe aprobar
    kps_2 = kps.copy()
    kps_2[2, 0] += 3.5
    eye_2 = eye.copy()
    eye_2[5:15, :] = 0.25
    live_seq = [
        DetectedFaceInfo(embedding=avg, bbox=bbox, kps=kps.copy(), det_score=0.95, sharpness=80.0, eye_patch=eye.copy()),
        DetectedFaceInfo(embedding=avg, bbox=bbox, kps=kps_2, det_score=0.95, sharpness=80.0, eye_patch=eye_2),
        DetectedFaceInfo(embedding=avg, bbox=bbox, kps=kps.copy(), det_score=0.95, sharpness=80.0, eye_patch=eye.copy()),
    ]
    live_ok2, _msg2, _metrics2 = face_engine.evaluate_liveness_sequence(live_seq)
    assert live_ok2 is True


def test_excel_template_bulk_import_preserve_face_and_pending_filter():
    with TestClient(app) as client:
        # 1. Descargar plantilla Excel (.xlsx)
        r_tpl = client.get("/api/admin/prestadores/plantilla-excel")
        assert r_tpl.status_code == 200
        assert "plantilla_importacion_prestadores.xlsx" in r_tpl.headers["content-disposition"]
        wb_tpl = openpyxl.load_workbook(io.BytesIO(r_tpl.content))
        assert "Plantilla Prestadores" in wb_tpl.sheetnames
        assert "Instrucciones" in wb_tpl.sheetnames
        headers = [c.value for c in wb_tpl["Plantilla Prestadores"][1]]
        for col in (
            "matricula",
            "nombre_completo",
            "institucion_educativa",
            "area_asignada",
            "horas_meta",
            "horas_previas",
            "pin_respaldo",
        ):
            assert col in headers

        # 2. Crear un Excel con filas válidas, fila vacía, PIN vacío y una fila con error
        wb_in = openpyxl.Workbook()
        ws = wb_in.active
        ws.title = "Plantilla Prestadores"
        ws.append(
            [
                "matricula",
                "nombre_completo",
                "ocupacion",
                "institucion_educativa",
                "area_asignada",
                "horas_meta",
                "horas_previas",
                "pin_respaldo",
            ]
        )
        ws.append(
            [
                "S22014821",
                "Ana Sofía Ramírez López",
                "Servicio Social",
                "Universidad Veracruzana",
                "Tesorería",
                480,
                120.5,
                "",  # debe tomar últimos 4 dígitos de matrícula: 4821
            ]
        )
        ws.append([None, None, None, None, None, None, None, None])  # fila vacía ignorada
        ws.append(
            [
                "S22019034",
                "Carlos Eduardo Méndez",
                "Prácticas",
                "Universidad Veracruzana",
                "Obras Públicas",
                "",  # default 240 para Prácticas
                45.0,
                "9034",
            ]
        )
        ws.append(["S99999999", "", "Servicio Social", "UV", "Catastro", 480, 0, ""])  # error: sin nombre

        buf = io.BytesIO()
        wb_in.save(buf)

        r_imp = client.post(
            "/api/admin/prestadores/importar-excel",
            files={
                "file": (
                    "padron.xlsx",
                    buf.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert r_imp.status_code == 200
        res = r_imp.json()
        assert res["creados"] == 2
        assert res["actualizados"] == 0
        assert res["omitidos"] == 1
        assert len(res["errores"]) == 1
        assert res["errores"][0]["fila"] == 5

        # Verificar que ambos quedaron como pendientes de biometría
        r_pend = client.get("/api/admin/prestadores", params={"solo_pendientes_biometria": "true"})
        assert r_pend.status_code == 200
        pendientes = r_pend.json()
        assert len(pendientes) == 2
        ana = next(p for p in pendientes if p["matricula"] == "S22014821")
        carlos = next(p for p in pendientes if p["matricula"] == "S22019034")
        assert ana["horas_previas"] == 120.5
        assert ana["tiene_biometria"] is False
        assert carlos["horas_meta"] == 240

        # Verificar que el PIN autogenerado de Ana (4821) es válido
        db = SessionLocal()
        try:
            from app.security import verify_secret

            ana_orm = db.get(Prestador, ana["id"])
            assert ana_orm is not None
            assert verify_secret("4821", ana_orm.pin_respaldo) is True
        finally:
            db.close()

        # 3. Capturar rostro para Ana + agregarle una asistencia
        rng = np.random.default_rng(101)
        vec = rng.normal(size=512).astype(np.float32)
        sid = None
        for _ in range(3):
            sid, cnt, err = face_engine.enrollment_store.add_sample(
                sid, vec + rng.normal(scale=0.01, size=512).astype(np.float32)
            )
            assert err is None
        assert cnt == 3

        r_face = client.put(
            f"/api/admin/prestadores/{ana['id']}",
            json={"enrollment_session_id": sid},
        )
        assert r_face.status_code == 200
        assert r_face.json()["tiene_biometria"] is True
        assert r_face.json()["horas_previas"] == 120.5

        r_asist = client.post(
            "/api/admin/asistencias",
            json={
                "prestador_id": ana["id"],
                "hora_entrada": "2026-12-07T09:00:00",
                "hora_salida": "2026-12-07T13:00:00",
            },
        )
        assert r_asist.status_code == 201

        # Solo Carlos debe quedar pendiente de biometría ahora
        r_pend2 = client.get("/api/admin/prestadores", params={"solo_pendientes_biometria": "true"})
        assert len(r_pend2.json()) == 1
        assert r_pend2.json()[0]["matricula"] == "S22019034"

        # 4. Re-importar Excel actualizando horas_previas y área de Ana -> NO debe borrar rostro ni asistencia
        wb_upd = openpyxl.Workbook()
        ws_u = wb_upd.active
        ws_u.append(["matricula", "nombre_completo", "institucion_educativa", "area_asignada", "horas_meta", "horas_previas"])
        ws_u.append(["S22014821", "Ana Sofía Ramírez López", "Universidad Veracruzana", "Recursos Humanos", 480, 150.0])
        buf_u = io.BytesIO()
        wb_upd.save(buf_u)

        r_reimp = client.post(
            "/api/admin/prestadores/importar-excel",
            files={
                "file": (
                    "actualizacion.xlsx",
                    buf_u.getvalue(),
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert r_reimp.status_code == 200
        assert r_reimp.json()["creados"] == 0
        assert r_reimp.json()["actualizados"] == 1

        r_list = client.get("/api/admin/prestadores", params={"q": "S22014821"})
        ana_after = r_list.json()[0]
        assert ana_after["tiene_biometria"] is True  # rostro intacto
        assert ana_after["area_asignada"] == "Recursos Humanos"
        assert ana_after["horas_previas"] == 150.0
        assert ana_after["horas_en_sistema"] == pytest.approx(4.0, abs=0.01)  # asistencia intacta
        assert ana_after["horas_acumuladas"] == pytest.approx(154.0, abs=0.01)


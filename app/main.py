"""Aplicación principal FastAPI: Kiosco Biométrico y Panel de Administración."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import date, datetime
import hmac
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload

from app.camera import camera_manager
from app.config import settings
from app.database import (
    Base,
    SessionLocal,
    create_sqlite_backup_bytes,
    engine,
    ensure_daily_backup,
    ensure_schema_migrations,
    get_db,
)
from app.excel_import import build_import_template_excel, import_prestadores_from_excel
from app.face_engine import (
    decode_base64_frame,
    face_engine,
    serialize_embedding,
)
from app.models import (
    OCUPACION_PRACTICAS,
    OCUPACION_SERVICIO_SOCIAL,
    Asistencia,
    Prestador,
    UsuarioAdmin,
)
from app.reports import build_attendance_excel, build_individual_excel
from app.schemas import (
    AsistenciaCorreccionRequest,
    AsistenciaItem,
    AsistenciaManualCreateRequest,
    AttendanceActionResponse,
    ChangePasswordRequest,
    EnrollSampleRequest,
    FaceTrackRequest,
    FacialRecognizeRequest,
    LoginRequest,
    NameCheckInRequest,
    PinCheckInRequest,
    PrestadorCreateRequest,
    PrestadorSummary,
    PrestadorUpdateRequest,
    QuickRegisterRequest,
)
from app.security import (
    COOKIE_NAME,
    create_session_token,
    get_optional_admin,
    hash_secret,
    require_admin,
    verify_secret,
)
from app.services import (
    corregir_asistencia,
    crear_asistencia_manual,
    default_horas_meta_para_ocupacion,
    ensure_default_admin,
    es_dia_habil,
    generar_matricula_unica,
    generar_pin_aleatorio_hash,
    get_areas_catalogo,
    get_areas_registradas,
    get_horas_map,
    get_salidas_pendientes_anteriores,
    nombre_dia_es,
    registrar_asistencia,
    registrar_por_id,
    registrar_por_pin,
)

APP_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Inicializa tablas SQLite, aplica migraciones seguras y garantiza el usuario admin."""
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
    db = SessionLocal()
    try:
        ensure_default_admin(db)
    finally:
        db.close()
    try:
        ensure_daily_backup()
    except Exception:
        pass
    face_engine.invalidate_cache()
    yield
    camera_manager.release()


app = FastAPI(
    title=settings.app_title,
    version="2.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))


def _build_prestador_summary(p: Prestador, horas_map: dict[int, float]) -> PrestadorSummary:
    prev = round(float(p.horas_previas or 0.0), 2)
    en_sis = round(horas_map.get(p.id, 0.0), 2)
    acum = round(prev + en_sis, 2)
    rest = round(max(0.0, float(p.horas_meta) - acum), 2)
    pct = round(min(100.0, (acum / p.horas_meta) * 100.0), 1) if p.horas_meta > 0 else 0.0
    return PrestadorSummary(
        id=p.id,
        matricula=p.matricula,
        nombre=p.nombre or p.nombre_completo,
        apellidos=p.apellidos or "",
        nombre_completo=p.nombre_completo,
        ocupacion=p.ocupacion or OCUPACION_SERVICIO_SOCIAL,
        institucion_educativa=p.institucion_educativa or "",
        area_asignada=p.area_asignada,
        horas_meta=p.horas_meta,
        horas_previas=prev,
        horas_en_sistema=en_sis,
        horas_acumuladas=acum,
        horas_restantes=rest,
        porcentaje_avance=pct,
        tiene_biometria=p.face_embedding is not None,
        activo=p.activo,
        fecha_registro=p.fecha_registro,
    )


def _build_asistencia_item(a: Asistencia, horas_map: dict[int, float]) -> AsistenciaItem:
    p = a.prestador
    acum = round(float(p.horas_previas or 0.0) + horas_map.get(p.id, 0.0), 2)
    pct = round(min(100.0, (acum / p.horas_meta) * 100.0), 1) if p.horas_meta > 0 else 0.0
    return AsistenciaItem(
        id=a.id,
        prestador_id=p.id,
        matricula=p.matricula,
        nombre_completo=p.nombre_completo,
        ocupacion=p.ocupacion or OCUPACION_SERVICIO_SOCIAL,
        institucion_educativa=p.institucion_educativa or "",
        area_asignada=p.area_asignada,
        fecha=a.fecha,
        dia_semana=nombre_dia_es(a.fecha),
        hora_entrada=a.hora_entrada,
        hora_salida=a.hora_salida,
        horas_sesion=a.horas_sesion,
        metodo_registro=a.metodo_registro,
        observaciones=a.observaciones,
        horas_acumuladas_prestador=acum,
        horas_meta_prestador=p.horas_meta,
        porcentaje_avance=pct,
    )


def _check_duplicate_face(db: Session, embedding, exclude_id: int | None = None) -> None:
    rows = (
        db.query(Prestador.id, Prestador.face_embedding)
        .filter(Prestador.activo.is_(True), Prestador.face_embedding.is_not(None))
        .all()
    )
    dup_id, dup_sim = face_engine.find_duplicate_face(
        embedding, rows, exclude_id=exclude_id
    )
    if dup_id is not None:
        existing = db.get(Prestador, dup_id)
        nombre_dup = existing.nombre_completo if existing else f"ID {dup_id}"
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Este rostro ya está registrado para '{nombre_dup}' "
                f"(similitud {dup_sim * 100:.0f}%). Evita duplicar registros."
            ),
        )


# ==============================================================================
# Vistas Web (100% locales sin dependencias externas)
# ==============================================================================


@app.get("/", response_class=HTMLResponse)
def kiosk_page(request: Request):
    hoy = date.today()
    return templates.TemplateResponse(
        request=request,
        name="kiosk.html",
        context={
            "app_title": settings.app_title,
            "municipality_name": settings.municipality_name,
            "camera_mode": settings.camera_mode,
            "liveness_enabled": settings.liveness_enabled,
            "cooldown_minutes": settings.cooldown_minutes,
            "only_weekdays": settings.only_weekdays,
            "es_dia_habil_hoy": es_dia_habil(hoy),
            "dia_semana_hoy": nombre_dia_es(hoy),
            "default_horas_meta": settings.default_horas_meta,
            "default_horas_meta_practicas": settings.default_horas_meta_practicas,
            "kiosk_require_admin_pin": bool(settings.kiosk_admin_pin),
            "kiosk_allow_quick_register": settings.kiosk_allow_quick_register,
        },
    )


@app.get("/admin/login", response_class=HTMLResponse)
def admin_login_page(request: Request):
    if not settings.admin_auth_enabled or get_optional_admin(request):
        return RedirectResponse(url="/admin", status_code=status.HTTP_302_FOUND)
    return templates.TemplateResponse(
        request=request,
        name="login.html",
        context={
            "app_title": settings.app_title,
            "municipality_name": settings.municipality_name,
        },
    )


@app.get("/admin", response_class=HTMLResponse)
def admin_dashboard_page(request: Request):
    admin_user = get_optional_admin(request)
    if not admin_user:
        return RedirectResponse(url="/admin/login", status_code=status.HTTP_302_FOUND)
    hoy = date.today()
    return templates.TemplateResponse(
        request=request,
        name="admin.html",
        context={
            "app_title": settings.app_title,
            "municipality_name": settings.municipality_name,
            "admin_username": admin_user,
            "admin_auth_enabled": settings.admin_auth_enabled,
            "camera_mode": settings.camera_mode,
            "default_horas_meta": settings.default_horas_meta,
            "default_horas_meta_practicas": settings.default_horas_meta_practicas,
            "only_weekdays": settings.only_weekdays,
            "es_dia_habil_hoy": es_dia_habil(hoy),
            "dia_semana_hoy": nombre_dia_es(hoy),
        },
    )


# ==============================================================================
# Salud, Diagnóstico y Cámara Local OpenCV
# ==============================================================================


@app.get("/api/health")
def health_check(db: Session = Depends(get_db)):
    hoy = date.today()
    total_activos = (
        db.query(func.count(Prestador.id)).filter(Prestador.activo.is_(True)).scalar() or 0
    )
    return {
        "status": "ok",
        "app_title": settings.app_title,
        "municipality_name": settings.municipality_name,
        "server_time": datetime.now().isoformat(),
        "dia_semana": nombre_dia_es(hoy),
        "es_dia_habil": es_dia_habil(hoy),
        "only_weekdays": settings.only_weekdays,
        "admin_auth_enabled": settings.admin_auth_enabled,
        "database": str(settings.database_path),
        "prestadores_activos": int(total_activos),
        "camera": camera_manager.get_status(),
        "face_engine": face_engine.get_status(),
        "cooldown_minutes": settings.cooldown_minutes,
    }


@app.get("/api/camera/status")
def camera_status():
    return camera_manager.get_status()


@app.get("/api/camera/stream")
def camera_stream():
    """Flujo MJPEG desde OpenCV (útil cuando CAMERA_MODE=opencv)."""
    test_frame = camera_manager.read_frame()
    if test_frame is None:
        status_info = camera_manager.get_status()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=status_info.get("last_error") or "Cámara local no disponible.",
        )
    del test_frame
    return StreamingResponse(
        camera_manager.mjpeg_stream(fps=15.0),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )


@app.post("/api/camera/release")
def release_camera():
    camera_manager.release()
    return {"released": True}


# ==============================================================================
# Endpoints del Kiosco / Checador
# ==============================================================================


@app.get("/api/kiosk/areas")
def kiosk_areas(db: Session = Depends(get_db)):
    return {
        "areas_catalogo": get_areas_catalogo(db),
        "areas_registradas": get_areas_registradas(db),
    }


@app.get("/api/kiosk/search-prestadores")
def kiosk_search_prestadores(
    q: str | None = Query(default=None),
    area: str | None = Query(default=None),
    db: Session = Depends(get_db),
):
    """Busca personas activas por nombre, apellidos o área para el botón 'Registrar con Nombre'."""
    query = db.query(Prestador).filter(Prestador.activo.is_(True))
    if area and area.strip():
        query = query.filter(Prestador.area_asignada == area.strip())
    if q and q.strip():
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                Prestador.nombre.ilike(term),
                Prestador.apellidos.ilike(term),
                Prestador.nombre_completo.ilike(term),
                Prestador.area_asignada.ilike(term),
                Prestador.matricula.ilike(term),
            )
        )

    prestadores = (
        query.order_by(Prestador.nombre_completo.asc()).limit(30).all()
    )
    hoy = date.today()
    abiertas_hoy = {
        row[0]
        for row in db.query(Asistencia.prestador_id)
        .filter(Asistencia.fecha == hoy, Asistencia.hora_salida.is_(None))
        .all()
    }
    horas_map = get_horas_map(db)

    items = []
    for p in prestadores:
        acum = round(float(p.horas_previas or 0.0) + horas_map.get(p.id, 0.0), 2)
        items.append(
            {
                "id": p.id,
                "matricula": p.matricula,
                "nombre": p.nombre or p.nombre_completo,
                "apellidos": p.apellidos or "",
                "nombre_completo": p.nombre_completo,
                "ocupacion": p.ocupacion or OCUPACION_SERVICIO_SOCIAL,
                "area_asignada": p.area_asignada,
                "horas_acumuladas": acum,
                "horas_meta": p.horas_meta,
                "tiene_biometria": p.face_embedding is not None,
                "en_turno_hoy": p.id in abiertas_hoy,
            }
        )
    return {"items": items}


@app.post("/api/kiosk/track")
def kiosk_track_face(payload: FaceTrackRequest):
    """Devuelve 68 puntos faciales normalizados en RAM para la malla verde en tiempo real."""
    frame = None
    if payload.use_server_camera or (not payload.frame and settings.camera_mode == "opencv"):
        frame = camera_manager.read_frame()
    elif payload.frame:
        frame = decode_base64_frame(payload.frame)

    if frame is None:
        return {"detected": False, "busy": False}

    try:
        return face_engine.track_face_landmarks(frame)
    finally:
        del frame


@app.post("/api/kiosk/recognize", response_model=AttendanceActionResponse)
def kiosk_recognize(
    payload: FacialRecognizeRequest,
    db: Session = Depends(get_db),
):
    """Recibe ráfaga de cuadros en RAM (o captura desde cámara OpenCV),
    ejecuta prueba de vida, extrae embedding y:
    - Si coincide con un prestador activo -> registra Entrada/Salida (solo lunes-viernes).
    - Si NO está registrado -> guarda temporalmente el vector en RAM y devuelve
      `pending_enrollment_session_id` para abrir en automático el formulario de alta rápida.
    """
    frames = []
    if payload.use_server_camera or (not payload.frames and settings.camera_mode == "opencv"):
        frames = camera_manager.capture_burst(
            count=max(3, settings.liveness_min_frames), interval_sec=0.28
        )
        if not frames:
            cam_info = camera_manager.get_status()
            return AttendanceActionResponse(
                status="error",
                message=cam_info.get("last_error") or "No se pudo capturar imagen de la cámara local.",
            )
    else:
        for encoded in payload.frames[:6]:
            decoded = decode_base64_frame(encoded)
            if decoded is not None:
                frames.append(decoded)
        if not frames:
            return AttendanceActionResponse(
                status="error",
                message="No se recibieron cuadros válidos de la cámara.",
            )

    embedding, live_ok, live_msg, _metrics = face_engine.verify_liveness_and_extract(frames)
    if embedding is None:
        return AttendanceActionResponse(
            status="liveness_failed" if not live_ok else "error",
            message=live_msg,
            liveness_detail=live_msg,
        )

    def _load_active_embeddings() -> list[tuple[int, bytes]]:
        return (
            db.query(Prestador.id, Prestador.face_embedding)
            .filter(Prestador.activo.is_(True), Prestador.face_embedding.is_not(None))
            .all()
        )

    matched_id, similarity = face_engine.match_embedding_cached(
        embedding, _load_active_embeddings
    )

    if matched_id is None:
        if not settings.kiosk_allow_quick_register:
            return AttendanceActionResponse(
                status="no_match",
                message="Rostro no registrado. Solicita a la administradora tu alta en el Panel Admin.",
                similitud=similarity,
                liveness_detail=live_msg,
            )
        # Persona nueva detectada: guardar vector en RAM y devolver session_id para alta automática
        pending_sid = face_engine.enrollment_store.create_session_from_embedding(embedding)
        return AttendanceActionResponse(
            status="no_match",
            message="Persona nueva detectada. Completa sus datos para registrarla ahora.",
            similitud=similarity,
            liveness_detail=live_msg,
            pending_enrollment_session_id=pending_sid,
        )

    prestador = db.get(Prestador, matched_id)
    if prestador is None:
        face_engine.invalidate_cache()
        if not settings.kiosk_allow_quick_register:
            return AttendanceActionResponse(
                status="no_match",
                message="Rostro no registrado. Solicita a la administradora tu alta en el Panel Admin.",
            )
        pending_sid = face_engine.enrollment_store.create_session_from_embedding(embedding)
        return AttendanceActionResponse(
            status="no_match",
            message="Persona nueva detectada. Completa sus datos para registrarla ahora.",
            pending_enrollment_session_id=pending_sid,
        )

    result = registrar_asistencia(
        db=db,
        prestador=prestador,
        metodo_registro="Facial",
        similitud=similarity,
    )
    result["liveness_detail"] = live_msg
    return AttendanceActionResponse(**result)


@app.post("/api/kiosk/quick-register", status_code=status.HTTP_201_CREATED)
def kiosk_quick_register(
    payload: QuickRegisterRequest,
    db: Session = Depends(get_db),
):
    """Alta rápida automática desde el Kiosco (solo si KIOSK_ALLOW_QUICK_REGISTER=true)."""
    if not settings.kiosk_allow_quick_register:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El alta rápida desde el kiosco está desactivada. Solicita a la administradora tu registro en el Panel Admin.",
        )
    embedding_blob: bytes | None = None
    if payload.enrollment_session_id:
        avg_vec, err = face_engine.enrollment_store.pop_averaged_embedding(
            payload.enrollment_session_id, min_samples=1
        )
        if avg_vec is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=err or "La captura facial expiró. Intenta escanear de nuevo.",
            )
        _check_duplicate_face(db, avg_vec)
        embedding_blob = serialize_embedding(avg_vec)

    matricula = payload.matricula or generar_matricula_unica(db, payload.ocupacion)
    existente = (
        db.query(Prestador).filter(Prestador.matricula == matricula).first()
    )
    if existente is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un registro con la matrícula '{matricula}'.",
        )

    horas_meta = (
        payload.horas_meta
        if payload.horas_meta is not None
        else default_horas_meta_para_ocupacion(payload.ocupacion)
    )
    nombre_completo = f"{payload.nombre} {payload.apellidos}".strip()

    nuevo = Prestador(
        matricula=matricula,
        nombre=payload.nombre,
        apellidos=payload.apellidos,
        nombre_completo=nombre_completo,
        ocupacion=payload.ocupacion,
        institucion_educativa=payload.institucion_educativa,
        area_asignada=payload.area_asignada,
        horas_meta=horas_meta,
        horas_previas=round(float(payload.horas_previas or 0.0), 2),
        face_embedding=embedding_blob,
        pin_respaldo=generar_pin_aleatorio_hash(),
        activo=True,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    face_engine.invalidate_cache()

    attendance_result = None
    if payload.registrar_entrada_inmediata:
        metodo = "Facial" if embedding_blob is not None else "Nombre"
        attendance_result = registrar_asistencia(
            db=db,
            prestador=nuevo,
            metodo_registro=metodo,
        )

    horas_map = get_horas_map(db)
    return {
        "prestador": _build_prestador_summary(nuevo, horas_map).model_dump(mode="json"),
        "attendance": attendance_result,
    }


@app.post("/api/kiosk/name-checkin", response_model=AttendanceActionResponse)
def kiosk_name_checkin(
    payload: NameCheckInRequest,
    db: Session = Depends(get_db),
):
    """Registro de respaldo por nombre cuando falla la cámara (protegido por PIN de administradora si está configurado)."""
    expected_pin = settings.kiosk_admin_pin
    if expected_pin:
        provided_pin = (payload.admin_pin or "").strip()
        if not provided_pin or not hmac.compare_digest(provided_pin, expected_pin):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="PIN de administradora requerido o incorrecto para autorizar el registro sin cámara.",
            )
    result = registrar_por_id(
        db=db,
        prestador_id=payload.prestador_id,
        metodo_registro="Nombre",
    )
    return AttendanceActionResponse(**result)


@app.post("/api/kiosk/pin", response_model=AttendanceActionResponse)
def kiosk_pin_checkin(
    payload: PinCheckInRequest,
    db: Session = Depends(get_db),
):
    """Registro alternativo mediante Matrícula y PIN de 4 dígitos."""
    result = registrar_por_pin(db=db, matricula=payload.matricula, pin=payload.pin)
    return AttendanceActionResponse(**result)


@app.get("/api/kiosk/recent")
def kiosk_recent_events(db: Session = Depends(get_db)):
    """Últimos 8 movimientos del día para referencia rápida en el Kiosco."""
    hoy = date.today()
    registros = (
        db.query(Asistencia)
        .options(joinedload(Asistencia.prestador))
        .filter(Asistencia.fecha == hoy)
        .order_by(Asistencia.id.desc())
        .limit(8)
        .all()
    )
    items = []
    for r in registros:
        tipo = "Salida" if r.hora_salida else "Entrada"
        hora_ref = r.hora_salida or r.hora_entrada
        items.append(
            {
                "nombre_completo": r.prestador.nombre_completo,
                "ocupacion": r.prestador.ocupacion,
                "area_asignada": r.prestador.area_asignada,
                "tipo": tipo,
                "hora": hora_ref.strftime("%H:%M:%S"),
                "horas_sesion": r.horas_sesion,
                "metodo_registro": r.metodo_registro,
            }
        )
    return {
        "fecha": hoy.isoformat(),
        "dia_semana": nombre_dia_es(hoy),
        "es_dia_habil": es_dia_habil(hoy),
        "items": items,
    }


# ==============================================================================
# Autenticación Administrativa (solo activa si ADMIN_AUTH_ENABLED=true)
# ==============================================================================


@app.post("/api/auth/login")
def admin_login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
):
    if not settings.admin_auth_enabled:
        return {"authenticated": True, "username": "Administradora", "token": ""}

    user = (
        db.query(UsuarioAdmin)
        .filter(
            UsuarioAdmin.username == payload.username.strip(),
            UsuarioAdmin.activo.is_(True),
        )
        .first()
    )
    if user is None or not verify_secret(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos.",
        )

    token = create_session_token(user.username)
    response.set_cookie(
        key=COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        max_age=settings.session_expire_hours * 3600,
    )
    return {"authenticated": True, "username": user.username, "token": token}


@app.post("/api/auth/logout")
def admin_logout(response: Response):
    response.delete_cookie(COOKIE_NAME)
    return {"authenticated": False}


@app.get("/api/auth/me")
def admin_me(admin_user: str = Depends(require_admin)):
    return {
        "authenticated": True,
        "username": admin_user,
        "admin_auth_enabled": settings.admin_auth_enabled,
    }


@app.post("/api/auth/change-password")
def admin_change_password(
    payload: ChangePasswordRequest,
    admin_user: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(UsuarioAdmin).filter(UsuarioAdmin.username == admin_user).first()
    if user is None or not verify_secret(payload.current_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La contraseña actual es incorrecta.",
        )
    user.password_hash = hash_secret(payload.new_password)
    db.commit()
    return {"updated": True, "message": "Contraseña actualizada correctamente."}


# ==============================================================================
# Panel de Administración (Acceso directo sin login por defecto)
# ==============================================================================


@app.get("/api/admin/dashboard")
def admin_dashboard(
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    hoy = date.today()
    total_activos = (
        db.query(func.count(Prestador.id)).filter(Prestador.activo.is_(True)).scalar() or 0
    )
    total_inactivos = (
        db.query(func.count(Prestador.id)).filter(Prestador.activo.is_(False)).scalar() or 0
    )
    total_servicio_social = (
        db.query(func.count(Prestador.id))
        .filter(
            Prestador.activo.is_(True),
            Prestador.ocupacion == OCUPACION_SERVICIO_SOCIAL,
        )
        .scalar()
        or 0
    )
    total_practicas = (
        db.query(func.count(Prestador.id))
        .filter(
            Prestador.activo.is_(True),
            Prestador.ocupacion == OCUPACION_PRACTICAS,
        )
        .scalar()
        or 0
    )

    horas_sistema_globales = (
        db.query(func.coalesce(func.sum(Asistencia.horas_sesion), 0.0)).scalar() or 0.0
    )
    horas_previas_globales = (
        db.query(func.coalesce(func.sum(Prestador.horas_previas), 0.0)).scalar() or 0.0
    )
    horas_globales = float(horas_previas_globales) + float(horas_sistema_globales)

    asistencias_hoy = (
        db.query(Asistencia)
        .options(joinedload(Asistencia.prestador))
        .filter(Asistencia.fecha == hoy)
        .order_by(Asistencia.hora_entrada.desc())
        .all()
    )

    presentes_ids = {a.prestador_id for a in asistencias_hoy}
    en_turno = [a for a in asistencias_hoy if a.hora_salida is None]
    pendientes_anteriores = get_salidas_pendientes_anteriores(db, hoy)

    horas_map = get_horas_map(db)
    activos_list = db.query(Prestador).filter(Prestador.activo.is_(True)).all()
    metas_completadas = sum(
        1
        for p in activos_list
        if round(float(p.horas_previas or 0.0) + horas_map.get(p.id, 0.0), 2)
        >= p.horas_meta
    )

    return {
        "fecha_hoy": hoy.isoformat(),
        "dia_semana": nombre_dia_es(hoy),
        "es_dia_habil": es_dia_habil(hoy),
        "only_weekdays": settings.only_weekdays,
        "total_activos": int(total_activos),
        "total_inactivos": int(total_inactivos),
        "total_servicio_social": int(total_servicio_social),
        "total_practicas": int(total_practicas),
        "presentes_hoy": len(presentes_ids),
        "en_turno_ahora": len(en_turno),
        "salidas_pendientes_anteriores_count": len(pendientes_anteriores),
        "salidas_pendientes_anteriores": [
            {
                "id": a.id,
                "fecha": a.fecha.isoformat(),
                "nombre_completo": a.prestador.nombre_completo,
                "area_asignada": a.prestador.area_asignada,
                "hora_entrada": a.hora_entrada.isoformat(),
            }
            for a in pendientes_anteriores[:10]
        ],
        "horas_previas_globales": round(float(horas_previas_globales), 2),
        "horas_sistema_globales": round(float(horas_sistema_globales), 2),
        "horas_acumuladas_globales": round(float(horas_globales), 2),
        "metas_completadas": metas_completadas,
        "areas": get_areas_registradas(db),
        "areas_catalogo": get_areas_catalogo(db),
        "face_engine": face_engine.get_status(),
        "camera": camera_manager.get_status(),
        "presentes_detalle": [
            {
                "asistencia_id": a.id,
                "prestador_id": a.prestador_id,
                "matricula": a.prestador.matricula,
                "nombre_completo": a.prestador.nombre_completo,
                "ocupacion": a.prestador.ocupacion,
                "area_asignada": a.prestador.area_asignada,
                "hora_entrada": a.hora_entrada.strftime("%H:%M:%S"),
                "hora_salida": a.hora_salida.strftime("%H:%M:%S") if a.hora_salida else None,
                "horas_sesion": a.horas_sesion,
                "metodo_registro": a.metodo_registro,
            }
            for a in asistencias_hoy[:30]
        ],
    }


@app.post("/api/admin/prestadores/enroll-sample")
def admin_enroll_sample(
    payload: EnrollSampleRequest,
    _admin: str = Depends(require_admin),
):
    """Captura una muestra facial en memoria (3 muestras para promediar). No guarda fotos."""
    if payload.use_server_camera or (not payload.frame and settings.camera_mode == "opencv"):
        frame = camera_manager.read_frame()
        if frame is None:
            cam_info = camera_manager.get_status()
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=cam_info.get("last_error") or "No se pudo capturar imagen de la cámara local.",
            )
    else:
        frame = decode_base64_frame(payload.frame or "")
        if frame is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Imagen facial inválida.",
            )

    try:
        info, err = face_engine.detect_primary_face(frame)
    finally:
        del frame

    if info is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=err or "No se detectó un rostro válido en la muestra.",
        )

    if info.sharpness < settings.liveness_min_sharpness * 0.7:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="La muestra está demasiado borrosa. Mantén quieto el rostro con buena iluminación.",
        )

    session_id, count, sample_err = face_engine.enrollment_store.add_sample(
        session_id=payload.session_id,
        embedding=info.embedding,
        max_samples=3,
    )
    if sample_err and count < 3:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=sample_err)

    return {
        "session_id": session_id,
        "samples_collected": count,
        "samples_required": 3,
        "complete": count >= 3,
        "det_score": round(info.det_score, 3),
        "sharpness": round(info.sharpness, 1),
        "message": (
            "¡3/3 muestras biométricas listas! Ya puedes guardar."
            if count >= 3
            else f"Muestra {count}/3 capturada correctamente (solo vector matemático en RAM)."
        ),
    }


@app.delete("/api/admin/prestadores/enroll-session/{session_id}")
def admin_cancel_enrollment(
    session_id: str,
    _admin: str = Depends(require_admin),
):
    face_engine.enrollment_store.clear_session(session_id)
    return {"cleared": True}


@app.get("/api/admin/prestadores/plantilla-excel")
def admin_download_import_template(_admin: str = Depends(require_admin)):
    """Descarga la plantilla Excel (.xlsx) oficial con ejemplos e instrucciones."""
    try:
        excel_bytes, filename = build_import_template_excel()
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/admin/prestadores/importar-excel")
async def admin_import_prestadores_excel(
    file: UploadFile = File(...),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Importación masiva de prestadores desde Excel (.xlsx).

    - Nuevas matrículas: crea prestadores activos marcados como 'Pendiente de biometría'.
    - Matrículas existentes: actualiza horas previas, meta, área e institución sin borrar rostro ni asistencias.
    """
    filename = (file.filename or "").lower()
    if filename and not filename.endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo debe estar en formato Excel moderno (.xlsx).",
        )

    raw_bytes = await file.read()
    if len(raw_bytes) > 15 * 1024 * 1024:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo excede el tamaño máximo permitido (15 MB).",
        )

    try:
        result = import_prestadores_from_excel(db=db, file_bytes=raw_bytes)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    face_engine.invalidate_cache()
    return result


@app.get("/api/admin/prestadores", response_model=list[PrestadorSummary])
def admin_list_prestadores(
    q: str | None = Query(default=None),
    area: str | None = Query(default=None),
    ocupacion: str | None = Query(default=None),
    solo_activos: bool = Query(default=False),
    solo_pendientes_biometria: bool = Query(default=False),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(Prestador)
    if solo_activos:
        query = query.filter(Prestador.activo.is_(True))
    if solo_pendientes_biometria:
        query = query.filter(Prestador.face_embedding.is_(None))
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
                Prestador.institucion_educativa.ilike(term),
                Prestador.area_asignada.ilike(term),
            )
        )

    prestadores = query.order_by(
        Prestador.activo.desc(), Prestador.area_asignada.asc(), Prestador.nombre_completo.asc()
    ).all()
    horas_map = get_horas_map(db)
    return [_build_prestador_summary(p, horas_map) for p in prestadores]


@app.post(
    "/api/admin/prestadores",
    response_model=PrestadorSummary,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_prestador(
    payload: PrestadorCreateRequest,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    matricula = payload.matricula or generar_matricula_unica(db, payload.ocupacion)
    existente = (
        db.query(Prestador).filter(Prestador.matricula == matricula).first()
    )
    if existente is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Ya existe un registro con la matrícula '{matricula}'.",
        )

    embedding_blob: bytes | None = None
    if payload.enrollment_session_id:
        avg_vec, err = face_engine.enrollment_store.pop_averaged_embedding(
            payload.enrollment_session_id, min_samples=3
        )
        if avg_vec is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=err or "No se pudo obtener el vector facial promediado.",
            )
        _check_duplicate_face(db, avg_vec)
        embedding_blob = serialize_embedding(avg_vec)
    elif not payload.permitir_sin_rostro:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Captura las 3 muestras faciales antes de guardar (o marca 'Registrar sin cámara por ahora').",
        )

    horas_meta = (
        payload.horas_meta
        if payload.horas_meta is not None
        else default_horas_meta_para_ocupacion(payload.ocupacion)
    )
    horas_prev = round(float(payload.horas_previas or 0.0), 2)
    pin_hash = (
        hash_secret(payload.pin_respaldo)
        if payload.pin_respaldo
        else generar_pin_aleatorio_hash()
    )

    nuevo = Prestador(
        matricula=matricula,
        nombre=payload.nombre or "",
        apellidos=payload.apellidos or "",
        nombre_completo=payload.nombre_completo or "",
        ocupacion=payload.ocupacion,
        institucion_educativa=payload.institucion_educativa or "",
        area_asignada=payload.area_asignada,
        horas_meta=horas_meta,
        horas_previas=horas_prev,
        face_embedding=embedding_blob,
        pin_respaldo=pin_hash,
        activo=True,
    )
    db.add(nuevo)
    db.commit()
    db.refresh(nuevo)
    face_engine.invalidate_cache()

    return _build_prestador_summary(nuevo, {})


@app.put("/api/admin/prestadores/{prestador_id}", response_model=PrestadorSummary)
def admin_update_prestador(
    prestador_id: int,
    payload: PrestadorUpdateRequest,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    prestador = db.get(Prestador, prestador_id)
    if prestador is None:
        raise HTTPException(status_code=404, detail="Persona no encontrada.")

    if payload.nombre is not None or payload.apellidos is not None:
        new_nom = " ".join((payload.nombre if payload.nombre is not None else prestador.nombre).strip().split())
        new_ape = " ".join((payload.apellidos if payload.apellidos is not None else prestador.apellidos).strip().split())
        prestador.nombre = new_nom
        prestador.apellidos = new_ape
        prestador.nombre_completo = f"{new_nom} {new_ape}".strip()
    elif payload.nombre_completo is not None:
        full = " ".join(payload.nombre_completo.strip().split())
        prestador.nombre_completo = full

    if payload.ocupacion is not None:
        prestador.ocupacion = payload.ocupacion
    if payload.institucion_educativa is not None:
        prestador.institucion_educativa = " ".join(payload.institucion_educativa.strip().split())
    if payload.area_asignada is not None:
        prestador.area_asignada = " ".join(payload.area_asignada.strip().split())
    if payload.horas_meta is not None:
        prestador.horas_meta = payload.horas_meta
    if payload.horas_previas is not None:
        prestador.horas_previas = round(float(payload.horas_previas), 2)
    if payload.pin_respaldo is not None:
        prestador.pin_respaldo = hash_secret(payload.pin_respaldo)
    if payload.activo is not None:
        prestador.activo = payload.activo

    if payload.enrollment_session_id:
        avg_vec, err = face_engine.enrollment_store.pop_averaged_embedding(
            payload.enrollment_session_id, min_samples=3
        )
        if avg_vec is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=err or "Error al actualizar biometría facial.",
            )
        _check_duplicate_face(db, avg_vec, exclude_id=prestador.id)
        prestador.face_embedding = serialize_embedding(avg_vec)

    db.commit()
    db.refresh(prestador)
    face_engine.invalidate_cache()

    horas_map = get_horas_map(db)
    return _build_prestador_summary(prestador, horas_map)


@app.delete("/api/admin/prestadores/{prestador_id}")
def admin_delete_prestador(
    prestador_id: int,
    hard: bool = Query(default=False),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    prestador = db.get(Prestador, prestador_id)
    if prestador is None:
        raise HTTPException(status_code=404, detail="Persona no encontrada.")

    if hard:
        db.delete(prestador)
        db.commit()
        face_engine.invalidate_cache()
        return {"deleted": True, "mode": "hard"}

    prestador.activo = False
    db.commit()
    face_engine.invalidate_cache()
    return {"deleted": True, "mode": "soft", "activo": False}


@app.get("/api/admin/prestadores/{prestador_id}/detalle")
def admin_prestador_detalle(
    prestador_id: int,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Devuelve resumen e historial completo de una persona (para Hoja de Horas imprimible)."""
    prestador = db.get(Prestador, prestador_id)
    if prestador is None:
        raise HTTPException(status_code=404, detail="Persona no encontrada.")

    horas_map = get_horas_map(db)
    summary = _build_prestador_summary(prestador, horas_map)
    asistencias = (
        db.query(Asistencia)
        .filter(Asistencia.prestador_id == prestador.id)
        .order_by(Asistencia.fecha.asc(), Asistencia.hora_entrada.asc())
        .all()
    )
    return {
        "prestador": summary.model_dump(mode="json"),
        "asistencias": [
            {
                "id": a.id,
                "fecha": a.fecha.isoformat(),
                "dia_semana": nombre_dia_es(a.fecha),
                "hora_entrada": a.hora_entrada.strftime("%H:%M:%S"),
                "hora_salida": a.hora_salida.strftime("%H:%M:%S") if a.hora_salida else None,
                "horas_sesion": round(float(a.horas_sesion or 0.0), 2),
                "metodo_registro": a.metodo_registro,
                "observaciones": a.observaciones or "",
            }
            for a in asistencias
        ],
        "fecha_emision": datetime.now().strftime("%d/%m/%Y %H:%M"),
    }


@app.get("/api/admin/prestadores/{prestador_id}/excel")
def admin_export_individual_excel(
    prestador_id: int,
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """Descarga automática del conteo de horas e historial individual en Excel (.xlsx)."""
    prestador = db.get(Prestador, prestador_id)
    if prestador is None:
        raise HTTPException(status_code=404, detail="Persona no encontrada.")

    try:
        excel_bytes, filename = build_individual_excel(
            db=db,
            prestador=prestador,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
        )
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/admin/asistencias", response_model=list[AsistenciaItem])
def admin_list_asistencias(
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    area: str | None = Query(default=None),
    ocupacion: str | None = Query(default=None),
    q: str | None = Query(default=None),
    matricula: str | None = Query(default=None),
    solo_abiertas: bool = Query(default=False),
    limit: int = Query(default=200, ge=1, le=2000),
    offset: int = Query(default=0, ge=0),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = (
        db.query(Asistencia)
        .join(Prestador, Asistencia.prestador_id == Prestador.id)
        .options(joinedload(Asistencia.prestador))
    )
    if fecha_inicio is not None:
        query = query.filter(Asistencia.fecha >= fecha_inicio)
    if fecha_fin is not None:
        query = query.filter(Asistencia.fecha <= fecha_fin)
    if area and area.strip():
        query = query.filter(Prestador.area_asignada == area.strip())
    if ocupacion and ocupacion.strip():
        query = query.filter(Prestador.ocupacion == ocupacion.strip())

    search = q if (q and q.strip()) else matricula
    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Prestador.nombre.ilike(term),
                Prestador.apellidos.ilike(term),
                Prestador.nombre_completo.ilike(term),
                Prestador.matricula.ilike(term),
                Prestador.area_asignada.ilike(term),
            )
        )
    if solo_abiertas:
        query = query.filter(Asistencia.hora_salida.is_(None))

    rows = (
        query.order_by(Asistencia.fecha.desc(), Asistencia.hora_entrada.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    horas_map = get_horas_map(db)
    return [_build_asistencia_item(a, horas_map) for a in rows]


@app.post(
    "/api/admin/asistencias",
    response_model=AsistenciaItem,
    status_code=status.HTTP_201_CREATED,
)
def admin_create_asistencia_manual(
    payload: AsistenciaManualCreateRequest,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    prestador = db.get(Prestador, payload.prestador_id)
    if prestador is None:
        raise HTTPException(status_code=404, detail="Persona no encontrada.")

    try:
        creada = crear_asistencia_manual(
            db=db,
            prestador=prestador,
            hora_entrada=payload.hora_entrada,
            hora_salida=payload.hora_salida,
            observaciones=payload.observaciones,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    creada.prestador = prestador
    horas_map = get_horas_map(db)
    return _build_asistencia_item(creada, horas_map)


@app.put("/api/admin/asistencias/{asistencia_id}", response_model=AsistenciaItem)
def admin_corregir_asistencia(
    asistencia_id: int,
    payload: AsistenciaCorreccionRequest,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    asistencia = (
        db.query(Asistencia)
        .options(joinedload(Asistencia.prestador))
        .filter(Asistencia.id == asistencia_id)
        .first()
    )
    if asistencia is None:
        raise HTTPException(status_code=404, detail="Registro de asistencia no encontrado.")

    try:
        actualizada = corregir_asistencia(
            db=db,
            asistencia=asistencia,
            hora_salida=payload.hora_salida,
            hora_entrada=payload.hora_entrada,
            observaciones=payload.observaciones,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    horas_map = get_horas_map(db)
    return _build_asistencia_item(actualizada, horas_map)


@app.delete("/api/admin/asistencias/{asistencia_id}")
def admin_delete_asistencia(
    asistencia_id: int,
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    asistencia = db.get(Asistencia, asistencia_id)
    if asistencia is None:
        raise HTTPException(status_code=404, detail="Registro de asistencia no encontrado.")
    db.delete(asistencia)
    db.commit()
    return {"deleted": True, "id": asistencia_id}


@app.get("/api/admin/reportes/excel")
def admin_export_excel(
    fecha_inicio: date | None = Query(default=None),
    fecha_fin: date | None = Query(default=None),
    area: str | None = Query(default=None),
    ocupacion: str | None = Query(default=None),
    q: str | None = Query(default=None),
    matricula: str | None = Query(default=None),
    prestador_id: int | None = Query(default=None),
    _admin: str = Depends(require_admin),
    db: Session = Depends(get_db),
):
    try:
        excel_bytes, filename = build_attendance_excel(
            db=db,
            fecha_inicio=fecha_inicio,
            fecha_fin=fecha_fin,
            area=area,
            ocupacion=ocupacion,
            matricula=matricula,
            q=q,
            prestador_id=prestador_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc

    return Response(
        content=excel_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/admin/backup/db")
def admin_download_db_backup(_admin: str = Depends(require_admin)):
    """Descarga una copia consistente en caliente de la base de datos SQLite (WAL-safe)."""
    try:
        db_bytes = create_sqlite_backup_bytes()
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    filename = f"respaldo_checador_{stamp}.db"
    return Response(
        content=db_bytes,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

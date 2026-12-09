"""Motor de Reconocimiento Facial (InsightFace + ONNXRuntime CPU) y Prueba de Vida.

Cumplimiento biométrico:
- No se escriben ni almacenan imágenes crudas en disco ni en base de datos.
- Únicamente se conservan vectores matemáticos normalizados (embeddings float32).
- Incluye prueba de vida básica multi-cuadro (movimiento sutil + dinámica ocular + nitidez),
  inferencia thread-safe con Lock dedicado y comparación vectorizada con NumPy.
"""

from __future__ import annotations

import base64
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Callable

import cv2
import numpy as np

from app.config import settings

EMBEDDING_DIM = 512
ENROLLMENT_TTL_SECONDS = 600


@dataclass
class DetectedFaceInfo:
    embedding: np.ndarray
    bbox: np.ndarray
    kps: np.ndarray | None
    det_score: float
    sharpness: float
    eye_patch: np.ndarray | None


def normalize_embedding(vec: np.ndarray) -> np.ndarray:
    arr = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(arr))
    if norm <= 1e-12:
        raise ValueError("Vector facial inválido (norma cero).")
    return (arr / norm).astype(np.float32)


def serialize_embedding(vec: np.ndarray) -> bytes:
    """Serializa un embedding normalizado float32 a bytes para SQLite BLOB."""
    return normalize_embedding(vec).tobytes()


def deserialize_embedding(blob: bytes) -> np.ndarray:
    """Deserializa un BLOB de SQLite a un vector NumPy float32 normalizado."""
    arr = np.frombuffer(blob, dtype=np.float32).copy()
    return normalize_embedding(arr)


def cosine_similarity(vec_a: np.ndarray, vec_b: np.ndarray) -> float:
    a = normalize_embedding(vec_a)
    b = normalize_embedding(vec_b)
    return float(np.dot(a, b))


def average_embeddings(embeddings: list[np.ndarray]) -> np.ndarray:
    """Promedia múltiples muestras faciales y re-normaliza el vector resultante."""
    if not embeddings:
        raise ValueError("Se requiere al menos un embedding para promediar.")
    stacked = np.stack([normalize_embedding(e) for e in embeddings], axis=0)
    mean_vec = np.mean(stacked, axis=0)
    return normalize_embedding(mean_vec)


def decode_base64_frame(data_str: str) -> np.ndarray | None:
    """Decodifica una imagen base64/dataURL a un cuadro BGR exclusivamente en RAM."""
    if not data_str:
        return None
    raw = data_str.strip()
    if "," in raw and raw.startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        img_bytes = base64.b64decode(raw, validate=False)
        arr = np.frombuffer(img_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        del img_bytes
        del arr
        return frame
    except Exception:
        return None


def _compute_sharpness(frame: np.ndarray, bbox: np.ndarray) -> float:
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [int(round(v)) for v in bbox[:4]]
    x1 = max(0, min(w - 1, x1))
    y1 = max(0, min(h - 1, y1))
    x2 = max(x1 + 1, min(w, x2))
    y2 = max(y1 + 1, min(h, y2))
    roi = frame[y1:y2, x1:x2]
    if roi.size == 0:
        return 0.0
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    gray_resized = cv2.resize(gray, (120, 120), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(gray_resized, cv2.CV_64F).var())


def _extract_eye_patch(
    frame: np.ndarray, bbox: np.ndarray, kps: np.ndarray | None
) -> np.ndarray | None:
    """Extrae un parche gris normalizado de la región ocular para detectar parpadeo."""
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = [float(v) for v in bbox[:4]]
    face_w = max(1.0, x2 - x1)
    face_h = max(1.0, y2 - y1)

    if kps is not None and len(kps) >= 2:
        left_eye = kps[0]
        right_eye = kps[1]
        ex1 = int(max(0, min(left_eye[0], right_eye[0]) - face_w * 0.16))
        ex2 = int(min(w, max(left_eye[0], right_eye[0]) + face_w * 0.16))
        ey_mid = (left_eye[1] + right_eye[1]) / 2.0
        ey1 = int(max(0, ey_mid - face_h * 0.10))
        ey2 = int(min(h, ey_mid + face_h * 0.10))
    else:
        ex1 = int(max(0, x1 + face_w * 0.15))
        ex2 = int(min(w, x2 - face_w * 0.15))
        ey1 = int(max(0, y1 + face_h * 0.22))
        ey2 = int(min(h, y1 + face_h * 0.45))

    if ex2 - ex1 < 8 or ey2 - ey1 < 6:
        return None
    patch = frame[ey1:ey2, ex1:ex2]
    gray = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
    resized = cv2.resize(gray, (48, 20), interpolation=cv2.INTER_AREA)
    normalized = cv2.equalizeHist(resized).astype(np.float32) / 255.0
    return normalized


class EnrollmentMemoryStore:
    """Almacena temporalmente SOLO embeddings en RAM durante el alta biométrica."""

    def __init__(self, ttl_seconds: int = ENROLLMENT_TTL_SECONDS) -> None:
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}

    def _cleanup_locked(self) -> None:
        now = time.monotonic()
        expired = [
            sid
            for sid, data in self._sessions.items()
            if now - data["updated_at"] > self._ttl
        ]
        for sid in expired:
            del self._sessions[sid]

    def create_session_from_embedding(self, embedding: np.ndarray) -> str:
        """Guarda un embedding ya promediado (desde ráfaga del Kiosco) para alta inmediata."""
        vec = normalize_embedding(embedding)
        with self._lock:
            self._cleanup_locked()
            sid = uuid.uuid4().hex
            self._sessions[sid] = {
                "embeddings": [vec],
                "prebuilt": True,
                "updated_at": time.monotonic(),
            }
            return sid

    def add_sample(
        self, session_id: str | None, embedding: np.ndarray, max_samples: int = 3
    ) -> tuple[str, int, str | None]:
        vec = normalize_embedding(embedding)
        with self._lock:
            self._cleanup_locked()
            sid = session_id if session_id and session_id in self._sessions else uuid.uuid4().hex
            if sid not in self._sessions:
                self._sessions[sid] = {
                    "embeddings": [],
                    "prebuilt": False,
                    "updated_at": time.monotonic(),
                }

            samples: list[np.ndarray] = self._sessions[sid]["embeddings"]
            if len(samples) >= max_samples:
                return sid, len(samples), "Ya se completaron las 3 muestras requeridas."

            # Verificar consistencia con muestras anteriores (misma persona)
            if samples:
                sims = [cosine_similarity(prev, vec) for prev in samples]
                if min(sims) < 0.45:
                    return (
                        sid,
                        len(samples),
                        "El rostro no coincide con las muestras anteriores. Asegúrate de registrar a la misma persona.",
                    )

            samples.append(vec)
            self._sessions[sid]["updated_at"] = time.monotonic()
            return sid, len(samples), None

    def pop_averaged_embedding(
        self, session_id: str, min_samples: int = 3
    ) -> tuple[np.ndarray | None, str | None]:
        with self._lock:
            self._cleanup_locked()
            data = self._sessions.get(session_id)
            if not data:
                return (
                    None,
                    "La sesión de captura biométrica expiró o no existe. Captura el rostro nuevamente.",
                )
            samples: list[np.ndarray] = data["embeddings"]
            is_prebuilt = bool(data.get("prebuilt", False))
            if not is_prebuilt and len(samples) < min_samples:
                return (
                    None,
                    f"Faltan muestras faciales ({len(samples)}/{min_samples}). Captura las {min_samples} muestras antes de guardar.",
                )
            averaged = average_embeddings(samples)
            del self._sessions[session_id]
            return averaged, None

    def clear_session(self, session_id: str) -> None:
        with self._lock:
            self._sessions.pop(session_id, None)


class FaceEngine:
    """Motor biométrico basado en InsightFace + ONNXRuntime (CPU-only compatible)."""

    def __init__(self) -> None:
        self._load_lock = threading.Lock()
        self._infer_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._app: Any = None
        self._loaded: bool = False
        self._load_error: str | None = None
        self._model_name: str = settings.insightface_model
        self.enrollment_store = EnrollmentMemoryStore()

        # Caché vectorizada en memoria para acelerar matching en CPU
        self._cached_ids: list[int] | None = None
        self._cached_matrix: np.ndarray | None = None

    def invalidate_cache(self) -> None:
        """Limpia la caché de embeddings tras altas, ediciones o bajas en el padrón."""
        with self._cache_lock:
            self._cached_ids = None
            self._cached_matrix = None

    def ensure_loaded(self) -> tuple[bool, str]:
        """Carga lazy de InsightFace (ONNXRuntime CPU) con manejo limpio de errores."""
        if self._loaded and self._app is not None:
            return True, f"Motor InsightFace ({self._model_name}) listo en CPU."

        with self._load_lock:
            if self._loaded and self._app is not None:
                return True, f"Motor InsightFace ({self._model_name}) listo en CPU."

            try:
                import onnxruntime as ort  # noqa: F401
                from insightface.app import FaceAnalysis
            except ImportError as exc:
                self._load_error = (
                    f"Dependencias de reconocimiento facial no instaladas ({exc}). "
                    "Instala insightface y onnxruntime (ej. ejecutando instalar_windows.bat "
                    "o pip install -r requirements.txt)."
                )
                return False, self._load_error

            try:
                settings.insightface_root.mkdir(parents=True, exist_ok=True)
                providers = ["CPUExecutionProvider"]
                face_app = FaceAnalysis(
                    name=self._model_name,
                    root=str(settings.insightface_root),
                    providers=providers,
                )
                # ctx_id=-1 fuerza CPU en ONNXRuntime (sin GPU dedicada)
                face_app.prepare(ctx_id=-1, det_size=(480, 480))
                self._app = face_app
                self._loaded = True
                self._load_error = None
                return True, f"Motor InsightFace ({self._model_name}) cargado correctamente en CPU."
            except Exception as exc:
                self._load_error = (
                    f"No se pudo inicializar/descargar el modelo '{self._model_name}': {exc}. "
                    "Si es la primera ejecución, asegúrate de tener conexión a Internet para "
                    "descargar el modelo ONNX en models_cache/."
                )
                return False, self._load_error

    def get_status(self) -> dict[str, Any]:
        insightface_installed = False
        onnx_installed = False
        try:
            import onnxruntime  # noqa: F401

            onnx_installed = True
        except ImportError:
            pass
        try:
            import insightface  # noqa: F401

            insightface_installed = True
        except ImportError:
            pass

        return {
            "engine": "insightface + onnxruntime (CPU)",
            "model": self._model_name,
            "model_root": str(settings.insightface_root),
            "loaded": self._loaded,
            "insightface_installed": insightface_installed,
            "onnxruntime_installed": onnx_installed,
            "similarity_threshold": settings.face_similarity_threshold,
            "liveness_enabled": settings.liveness_enabled,
            "error": self._load_error,
        }

    def detect_primary_face(
        self, frame: np.ndarray
    ) -> tuple[DetectedFaceInfo | None, str | None]:
        """Detecta el rostro principal en un frame BGR y extrae su embedding.

        Rechaza escenas vacías o con dos rostros en primer plano simultáneamente.
        """
        ok, err = self.ensure_loaded()
        if not ok:
            return None, err

        if frame is None or frame.size == 0:
            return None, "Cuadro de imagen vacío."

        # Proteger la sesión ONNX ante llamadas concurrentes
        with self._infer_lock:
            faces = self._app.get(frame)

        if not faces:
            return None, "No se detectó ningún rostro frente a la cámara."

        valid_faces = [
            f
            for f in faces
            if float(getattr(f, "det_score", 1.0)) >= settings.face_det_score_threshold
        ]
        if not valid_faces:
            return None, "Rostro detectado con baja confianza. Acércate y mejora la iluminación."

        def _area(f: Any) -> float:
            b = f.bbox
            return max(0.0, float(b[2] - b[0])) * max(0.0, float(b[3] - b[1]))

        valid_faces.sort(key=_area, reverse=True)
        primary = valid_faces[0]
        primary_area = _area(primary)

        if len(valid_faces) > 1 and _area(valid_faces[1]) > primary_area * 0.45:
            return None, "Se detectaron varios rostros en primer plano. Pase una sola persona a la vez."

        raw_emb = getattr(primary, "normed_embedding", None)
        if raw_emb is None:
            raw_emb = getattr(primary, "embedding", None)
        if raw_emb is None:
            return None, "No se pudo extraer el vector biométrico del rostro."

        bbox = np.asarray(primary.bbox, dtype=np.float32)
        kps = getattr(primary, "kps", None)
        kps_arr = np.asarray(kps, dtype=np.float32) if kps is not None else None
        sharpness = _compute_sharpness(frame, bbox)
        eye_patch = _extract_eye_patch(frame, bbox, kps_arr)

        info = DetectedFaceInfo(
            embedding=normalize_embedding(raw_emb),
            bbox=bbox,
            kps=kps_arr,
            det_score=float(getattr(primary, "det_score", 1.0)),
            sharpness=sharpness,
            eye_patch=eye_patch,
        )
        return info, None

    def track_face_landmarks(self, frame: np.ndarray) -> dict[str, Any]:
        """Detección rápida (SCRFD + landmark_3d_68) solo para dibujar la malla verde en vivo.

        No bloquea si ya hay un reconocimiento activo; descarta el cuadro inmediatamente.
        """
        if not self._loaded or self._app is None:
            ok, err = self.ensure_loaded()
            if not ok:
                return {"detected": False, "busy": False, "error": err}

        if frame is None or frame.size == 0:
            return {"detected": False, "busy": False}

        # No competir ni bloquear un escaneo biométrico en curso
        if not self._infer_lock.acquire(blocking=False):
            return {"detected": False, "busy": True}

        try:
            h, w = frame.shape[:2]
            if h <= 0 or w <= 0:
                return {"detected": False, "busy": False}

            det_model = getattr(self._app, "det_model", None)
            models_dict = getattr(self._app, "models", {}) or {}
            lmk68_model = models_dict.get("landmark_3d_68")

            if det_model is not None and lmk68_model is not None:
                bboxes, kpss = det_model.detect(frame, max_num=1, metric="default")
                if bboxes is None or len(bboxes) == 0:
                    return {"detected": False, "busy": False}

                bbox = bboxes[0, :4]
                det_score = float(bboxes[0, 4])
                if det_score < max(0.35, settings.face_det_score_threshold - 0.15):
                    return {"detected": False, "busy": False}

                kps = kpss[0] if kpss is not None and len(kpss) > 0 else None
                from insightface.app.common import Face

                face_obj = Face(bbox=bbox, kps=kps, det_score=det_score)
                pts_raw = lmk68_model.get(frame, face_obj)
            else:
                faces = self._app.get(frame)
                if not faces:
                    return {"detected": False, "busy": False}
                primary = faces[0]
                bbox = primary.bbox[:4]
                det_score = float(getattr(primary, "det_score", 1.0))
                pts_raw = getattr(primary, "landmark_3d_68", None)
                kps = getattr(primary, "kps", None)

            norm_bbox = [
                round(max(0.0, min(1.0, float(bbox[0]) / w)), 4),
                round(max(0.0, min(1.0, float(bbox[1]) / h)), 4),
                round(max(0.0, min(1.0, float(bbox[2]) / w)), 4),
                round(max(0.0, min(1.0, float(bbox[3]) / h)), 4),
            ]

            points: list[list[float]] = []
            if pts_raw is not None:
                arr = np.asarray(pts_raw, dtype=np.float32)
                if arr.ndim == 2 and arr.shape[0] >= 68:
                    for i in range(68):
                        points.append(
                            [
                                round(max(0.0, min(1.0, float(arr[i, 0]) / w)), 4),
                                round(max(0.0, min(1.0, float(arr[i, 1]) / h)), 4),
                            ]
                        )

            kps_norm: list[list[float]] = []
            if kps is not None:
                k_arr = np.asarray(kps, dtype=np.float32)
                if k_arr.ndim == 2:
                    for pt in k_arr:
                        kps_norm.append(
                            [
                                round(max(0.0, min(1.0, float(pt[0]) / w)), 4),
                                round(max(0.0, min(1.0, float(pt[1]) / h)), 4),
                            ]
                        )

            return {
                "detected": True,
                "busy": False,
                "det_score": round(det_score, 3),
                "bbox": norm_bbox,
                "points": points,
                "kps": kps_norm,
            }
        except Exception:
            return {"detected": False, "busy": False}
        finally:
            self._infer_lock.release()

    def evaluate_liveness_sequence(
        self, detections: list[DetectedFaceInfo]
    ) -> tuple[bool, str, dict[str, float]]:
        """Evalúa prueba de vida básica sobre una secuencia de cuadros consecutivos."""
        if not settings.liveness_enabled:
            return True, "Prueba de vida desactivada por configuración.", {}

        if len(detections) < max(2, settings.liveness_min_frames):
            return (
                False,
                "No se capturaron suficientes cuadros faciales para verificar prueba de vida.",
                {"frames": float(len(detections))},
            )

        avg_sharpness = float(np.mean([d.sharpness for d in detections]))
        if avg_sharpness < settings.liveness_min_sharpness:
            return (
                False,
                "Imagen demasiado borrosa o con poca luz. Mejora la iluminación y mira de frente.",
                {"sharpness": round(avg_sharpness, 2)},
            )

        pair_sims: list[float] = []
        for i in range(len(detections) - 1):
            pair_sims.append(
                cosine_similarity(detections[i].embedding, detections[i + 1].embedding)
            )
        min_pair_sim = float(min(pair_sims))
        if min_pair_sim < 0.65:
            return (
                False,
                "Cambio brusco de rostro durante la verificación. Mantente frente a la cámara.",
                {"min_pair_sim": round(min_pair_sim, 3)},
            )

        kps_displacements: list[float] = []
        pose_shifts: list[float] = []
        eye_diffs: list[float] = []

        for i in range(len(detections) - 1):
            d1, d2 = detections[i], detections[i + 1]
            face_w = max(1.0, float(d1.bbox[2] - d1.bbox[0]))
            face_h = max(1.0, float(d1.bbox[3] - d1.bbox[1]))
            diag = float(np.hypot(face_w, face_h))

            if d1.kps is not None and d2.kps is not None and d1.kps.shape == d2.kps.shape:
                disp = float(np.mean(np.linalg.norm(d2.kps - d1.kps, axis=1)) / diag)
                kps_displacements.append(disp)

                eye_dist_1 = max(1.0, float(np.linalg.norm(d1.kps[1] - d1.kps[0])))
                eye_mid_1 = (d1.kps[0] + d1.kps[1]) / 2.0
                rel_nose_1 = (d1.kps[2] - eye_mid_1) / eye_dist_1

                eye_dist_2 = max(1.0, float(np.linalg.norm(d2.kps[1] - d2.kps[0])))
                eye_mid_2 = (d2.kps[0] + d2.kps[1]) / 2.0
                rel_nose_2 = (d2.kps[2] - eye_mid_2) / eye_dist_2

                pose_shifts.append(float(np.linalg.norm(rel_nose_2 - rel_nose_1)))
            else:
                c1 = np.array([(d1.bbox[0] + d1.bbox[2]) / 2, (d1.bbox[1] + d1.bbox[3]) / 2])
                c2 = np.array([(d2.bbox[0] + d2.bbox[2]) / 2, (d2.bbox[1] + d2.bbox[3]) / 2])
                kps_displacements.append(float(np.linalg.norm(c2 - c1) / diag))

            if d1.eye_patch is not None and d2.eye_patch is not None:
                eye_diffs.append(float(np.mean(np.abs(d2.eye_patch - d1.eye_patch))))

        max_motion = float(max(kps_displacements)) if kps_displacements else 0.0
        max_pose = float(max(pose_shifts)) if pose_shifts else 0.0
        max_eye = float(max(eye_diffs)) if eye_diffs else 0.0

        metrics = {
            "sharpness": round(avg_sharpness, 2),
            "motion": round(max_motion, 5),
            "pose_shift": round(max_pose, 5),
            "eye_change": round(max_eye, 4),
        }

        if max_motion > settings.liveness_max_motion:
            return (
                False,
                "Movimiento demasiado brusco. Mueve la cabeza suavemente o parpadea.",
                metrics,
            )

        has_motion = max_motion >= settings.liveness_min_motion
        has_blink_or_eye = max_eye >= 0.045
        has_pose = max_pose >= 0.008

        if not (has_motion or has_blink_or_eye or has_pose):
            return (
                False,
                "Imagen estática detectada. Parpadea o mueve ligeramente la cabeza frente a la cámara.",
                metrics,
            )

        return True, "Prueba de vida aprobada.", metrics

    def verify_liveness_and_extract(
        self, frames: list[np.ndarray]
    ) -> tuple[np.ndarray | None, bool, str, dict[str, float]]:
        """Procesa una ráfaga en RAM, valida prueba de vida y retorna embedding promedio."""
        ok, err = self.ensure_loaded()
        if not ok:
            return None, False, err, {}

        detections: list[DetectedFaceInfo] = []
        last_error: str | None = None
        try:
            for frame in frames:
                info, det_err = self.detect_primary_face(frame)
                if info is not None:
                    detections.append(info)
                elif det_err:
                    last_error = det_err
        finally:
            frames.clear()

        if not detections:
            return (
                None,
                False,
                last_error or "No se detectó ningún rostro frente a la cámara.",
                {},
            )

        live_ok, live_msg, metrics = self.evaluate_liveness_sequence(detections)
        if not live_ok:
            return None, False, live_msg, metrics

        avg_emb = average_embeddings([d.embedding for d in detections])
        return avg_emb, True, live_msg, metrics

    def _build_matrix(
        self, candidates: list[tuple[int, bytes]], expected_dim: int
    ) -> tuple[list[int], np.ndarray | None]:
        ids: list[int] = []
        vecs: list[np.ndarray] = []
        for prestador_id, blob in candidates:
            if not blob:
                continue
            try:
                cand_vec = deserialize_embedding(blob)
                if cand_vec.shape != (expected_dim,):
                    continue
                ids.append(int(prestador_id))
                vecs.append(cand_vec)
            except Exception:
                continue
        if not vecs:
            return [], None
        return ids, np.stack(vecs, axis=0)

    def match_embedding(
        self,
        query_embedding: np.ndarray,
        candidates: list[tuple[int, bytes]],
        threshold: float | None = None,
    ) -> tuple[int | None, float]:
        """Encuentra el prestador con mayor similitud coseno >= threshold (vectorizado)."""
        if not candidates:
            return None, 0.0

        min_sim = threshold if threshold is not None else settings.face_similarity_threshold
        query = normalize_embedding(query_embedding)
        ids, matrix = self._build_matrix(candidates, query.shape[0])
        if matrix is None:
            return None, 0.0

        sims = matrix @ query
        best_idx = int(np.argmax(sims))
        best_sim = float(sims[best_idx])

        if best_sim >= min_sim:
            return ids[best_idx], round(best_sim, 4)
        return None, round(max(0.0, best_sim), 4)

    def match_embedding_cached(
        self,
        query_embedding: np.ndarray,
        loader_fn: Callable[[], list[tuple[int, bytes]]],
        threshold: float | None = None,
    ) -> tuple[int | None, float]:
        """Usa una matriz NumPy en memoria para comparar contra todo el padrón en microsegundos."""
        min_sim = threshold if threshold is not None else settings.face_similarity_threshold
        query = normalize_embedding(query_embedding)

        with self._cache_lock:
            if self._cached_ids is None:
                rows = loader_fn()
                self._cached_ids, self._cached_matrix = self._build_matrix(rows, query.shape[0])
            ids = self._cached_ids
            matrix = self._cached_matrix

        if not ids or matrix is None:
            return None, 0.0

        sims = matrix @ query
        best_idx = int(np.argmax(sims))
        best_sim = float(sims[best_idx])

        if best_sim >= min_sim:
            return ids[best_idx], round(best_sim, 4)
        return None, round(max(0.0, best_sim), 4)

    def find_duplicate_face(
        self,
        query_embedding: np.ndarray,
        candidates: list[tuple[int, bytes]],
        exclude_id: int | None = None,
        threshold: float | None = None,
    ) -> tuple[int | None, float]:
        """Detecta si el rostro ya pertenece a otro prestador activo en el sistema."""
        filtered = [
            (pid, blob)
            for pid, blob in candidates
            if exclude_id is None or int(pid) != int(exclude_id)
        ]
        dup_threshold = (
            threshold if threshold is not None else settings.face_duplicate_threshold
        )
        return self.match_embedding(query_embedding, filtered, threshold=dup_threshold)


face_engine = FaceEngine()

"""Captura de cámara multiplataforma (macOS AVFoundation / Windows DirectShow + fallback).

Nota de privacidad: los cuadros capturados permanecen exclusivamente en RAM y
nunca se guardan en disco.
"""

from __future__ import annotations

import platform
import threading
import time
from typing import Generator

import cv2
import numpy as np

from app.config import settings


class CrossPlatformCamera:
    """Gestor thread-safe de cámara web compatible con macOS, Windows y Linux."""

    def __init__(
        self,
        camera_index: int | None = None,
        width: int | None = None,
        height: int | None = None,
    ) -> None:
        self.configured_index = (
            camera_index if camera_index is not None else settings.camera_index
        )
        self.width = width if width is not None else settings.camera_width
        self.height = height if height is not None else settings.camera_height

        self._lock = threading.Lock()
        self._cap: cv2.VideoCapture | None = None
        self._active_index: int | None = None
        self._active_backend: str | None = None
        self._last_error: str | None = None
        self._last_access: float = 0.0

    def _candidate_backends(self) -> list[tuple[int, int, str]]:
        """Construye la lista ordenada de (índice, backend_cv2, nombre) según el SO."""
        system = platform.system()
        indices = [self.configured_index]
        if self.configured_index != 0:
            indices.append(0)

        candidates: list[tuple[int, int, str]] = []
        if system == "Darwin":
            avf = getattr(cv2, "CAP_AVFOUNDATION", cv2.CAP_ANY)
            for idx in indices:
                candidates.append((idx, avf, "CAP_AVFOUNDATION"))
                candidates.append((idx, cv2.CAP_ANY, "CAP_ANY"))
        elif system == "Windows":
            dshow = getattr(cv2, "CAP_DSHOW", cv2.CAP_ANY)
            msmf = getattr(cv2, "CAP_MSMF", cv2.CAP_ANY)
            for idx in indices:
                candidates.append((idx, dshow, "CAP_DSHOW"))
                candidates.append((idx, msmf, "CAP_MSMF"))
                candidates.append((idx, cv2.CAP_ANY, "CAP_ANY"))
        else:
            v4l2 = getattr(cv2, "CAP_V4L2", cv2.CAP_ANY)
            for idx in indices:
                candidates.append((idx, v4l2, "CAP_V4L2"))
                candidates.append((idx, cv2.CAP_ANY, "CAP_ANY"))

        # Eliminar duplicados preservando el orden
        seen: set[tuple[int, int]] = set()
        unique: list[tuple[int, int, str]] = []
        for idx, backend, label in candidates:
            if (idx, backend) not in seen:
                seen.add((idx, backend))
                unique.append((idx, backend, label))
        return unique

    def _open_locked(self) -> bool:
        if self._cap is not None and self._cap.isOpened():
            return True

        self._release_locked()
        for idx, backend, label in self._candidate_backends():
            cap = None
            try:
                cap = cv2.VideoCapture(idx, backend)
                if not cap.isOpened():
                    cap.release()
                    continue

                cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
                # Leer un cuadro de prueba para asegurar que el dispositivo entrega video
                ok, test_frame = cap.read()
                if not ok or test_frame is None or test_frame.size == 0:
                    cap.release()
                    continue

                del test_frame
                self._cap = cap
                self._active_index = idx
                self._active_backend = label
                self._last_error = None
                self._last_access = time.monotonic()
                return True
            except Exception as exc:
                self._last_error = str(exc)
                if cap is not None:
                    try:
                        cap.release()
                    except Exception:
                        pass

        system = platform.system()
        if system == "Darwin":
            self._last_error = (
                "No se pudo abrir la cámara en macOS (CAP_AVFOUNDATION). "
                "Verifica permisos en Ajustes del Sistema > Privacidad y seguridad > Cámara."
            )
        elif system == "Windows":
            self._last_error = (
                "No se pudo abrir la cámara en Windows (CAP_DSHOW / índice 0). "
                "Verifica que la webcam esté conectada y libre de otras aplicaciones."
            )
        else:
            self._last_error = "No se encontró ninguna cámara web disponible."
        return False

    def _release_locked(self) -> None:
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
        self._cap = None
        self._active_index = None
        self._active_backend = None

    def release(self) -> None:
        with self._lock:
            self._release_locked()

    def get_status(self) -> dict:
        with self._lock:
            return {
                "os": platform.system(),
                "camera_mode": settings.camera_mode,
                "configured_index": self.configured_index,
                "is_open": bool(self._cap is not None and self._cap.isOpened()),
                "active_index": self._active_index,
                "active_backend": self._active_backend,
                "last_error": self._last_error,
            }

    def read_frame(self) -> np.ndarray | None:
        """Captura un único cuadro BGR en memoria o retorna None si falla."""
        with self._lock:
            if not self._open_locked():
                return None
            assert self._cap is not None
            ok, frame = self._cap.read()
            if not ok or frame is None:
                # Reintentar reabriendo una vez (común tras suspensión en Windows/macOS)
                self._release_locked()
                if not self._open_locked():
                    return None
                ok, frame = self._cap.read()
                if not ok or frame is None:
                    self._last_error = "La cámara dejó de responder al capturar cuadro."
                    return None
            self._last_access = time.monotonic()
            return frame.copy()

    def capture_burst(
        self, count: int = 3, interval_sec: float = 0.28
    ) -> list[np.ndarray]:
        """Captura una ráfaga de cuadros en memoria para prueba de vida."""
        frames: list[np.ndarray] = []
        for i in range(max(1, count)):
            frame = self.read_frame()
            if frame is not None:
                frames.append(frame)
            if i < count - 1:
                time.sleep(interval_sec)
        return frames

    def mjpeg_stream(self, fps: float = 15.0) -> Generator[bytes, None, None]:
        """Genera un flujo MJPEG en tiempo real exclusivamente desde RAM."""
        delay = 1.0 / max(1.0, fps)
        while True:
            frame = self.read_frame()
            if frame is None:
                break
            # Espejo horizontal natural para kiosco
            mirrored = cv2.flip(frame, 1)
            ok, encoded = cv2.imencode(
                ".jpg", mirrored, [int(cv2.IMWRITE_JPEG_QUALITY), 80]
            )
            del frame
            del mirrored
            if not ok:
                time.sleep(delay)
                continue
            payload = encoded.tobytes()
            del encoded
            yield (
                b"--frame\r\n"
                b"Content-Type: image/jpeg\r\n\r\n" + payload + b"\r\n"
            )
            time.sleep(delay)


camera_manager = CrossPlatformCamera()

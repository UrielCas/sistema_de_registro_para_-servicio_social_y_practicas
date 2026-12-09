"""Seguridad: hashing PBKDF2-SHA256 y sesiones opcionales HMAC-SHA256.

Por defecto (`ADMIN_AUTH_ENABLED=false`), el panel administrativo abre
directamente sin inicio de sesión porque lo opera una sola administradora en PC local.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Any

from fastapi import Depends, HTTPException, Request, status

from app.config import settings

COOKIE_NAME = "checador_admin_session"
PBKDF2_ITERATIONS = 200_000


def hash_secret(plain_value: str) -> str:
    """Genera un hash seguro PBKDF2-HMAC-SHA256 con salt aleatorio."""
    salt = secrets.token_hex(16)
    derived = hashlib.pbkdf2_hmac(
        "sha256",
        plain_value.encode("utf-8"),
        salt.encode("utf-8"),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${derived.hex()}"


def verify_secret(plain_value: str, stored_hash: str) -> bool:
    """Verifica un secreto en tiempo constante contra su hash almacenado."""
    if not stored_hash:
        return False
    try:
        scheme, iter_str, salt, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
    except (ValueError, AttributeError):
        return False

    derived = hashlib.pbkdf2_hmac(
        "sha256",
        plain_value.encode("utf-8"),
        salt.encode("utf-8"),
        iterations,
    )
    return hmac.compare_digest(derived.hex(), expected_hex)


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(data: str) -> bytes:
    padding = "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(data + padding)


def create_session_token(username: str, expire_hours: int | None = None) -> str:
    """Crea un token firmado con HMAC-SHA256 y expiración."""
    hours = expire_hours if expire_hours is not None else settings.session_expire_hours
    payload = {
        "sub": username,
        "iat": int(time.time()),
        "exp": int(time.time()) + int(hours * 3600),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    signature = hmac.new(
        settings.secret_key.encode("utf-8"),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).digest()
    sig_b64 = _b64url_encode(signature)
    return f"{payload_b64}.{sig_b64}"


def verify_session_token(token: str) -> dict[str, Any] | None:
    """Valida firma y expiración de un token de sesión. Retorna el payload o None."""
    if not token or "." not in token:
        return None
    try:
        payload_b64, sig_b64 = token.split(".", 1)
        expected_sig = hmac.new(
            settings.secret_key.encode("utf-8"),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).digest()
        provided_sig = _b64url_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        if not payload.get("sub"):
            return None
        return payload
    except Exception:
        return None


def extract_token_from_request(request: Request) -> str | None:
    """Obtiene el token desde la cookie HttpOnly o desde Authorization: Bearer."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.cookies.get(COOKIE_NAME)


def get_optional_admin(request: Request) -> str | None:
    """Retorna el usuario administrativo si el acceso está libre o la sesión es válida."""
    if not settings.admin_auth_enabled:
        return "Administradora"
    token = extract_token_from_request(request)
    if not token:
        return None
    payload = verify_session_token(token)
    return str(payload["sub"]) if payload else None


def require_admin(request: Request) -> str:
    """Dependencia FastAPI para rutas administrativas (libre si ADMIN_AUTH_ENABLED=false)."""
    if not settings.admin_auth_enabled:
        return "Administradora"
    username = get_optional_admin(request)
    if not username:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión administrativa requerida o expirada.",
        )
    return username


AdminUserDep = Depends(require_admin)

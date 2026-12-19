"""Autenticação simples via senha única (PAINEL_SENHA) com cookie assinado."""

from __future__ import annotations

import base64
import hashlib
import hmac
import time

from fastapi import Request

from pipoca.config import Settings

COOKIE_NAME = "pipoca_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 7  # 7 dias


def _sign(payload: str, secret: str) -> str:
    mac = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")


def create_session_token(secret: str, now: int | None = None) -> str:
    ts = int(now if now is not None else time.time())
    payload = f"pipoca:{ts}"
    sig = _sign(payload, secret)
    return f"{payload}.{sig}"


def verify_session_token(token: str | None, secret: str, now: int | None = None) -> bool:
    if not token or "." not in token:
        return False
    payload, sig = token.rsplit(".", 1)
    expected = _sign(payload, secret)
    if not hmac.compare_digest(sig, expected):
        return False
    parts = payload.split(":")
    if len(parts) != 2 or parts[0] != "pipoca":
        return False
    try:
        issued_at = int(parts[1])
    except ValueError:
        return False
    current = int(now if now is not None else time.time())
    return 0 <= (current - issued_at) <= SESSION_TTL_SECONDS


def verify_password(provided: str, settings: Settings) -> bool:
    if not settings.painel_senha:
        return True
    return hmac.compare_digest(provided.encode("utf-8"), settings.painel_senha.encode("utf-8"))


def is_authenticated(request: Request, settings: Settings) -> bool:
    if not settings.painel_senha:
        return True
    token = request.cookies.get(COOKIE_NAME)
    return verify_session_token(token, settings.session_secret)

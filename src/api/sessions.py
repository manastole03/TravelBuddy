"""
Anonymous browser sessions.

The cookie identifies who owns a trip. Only its hash is stored, so a database
leak cannot be replayed as a login. A Groq key typed into Settings is encrypted
and handed back to the browser as a cookie scripts can't read. The server keeps
no copy, so it works however many servers there are.
"""

import base64
import hashlib
import secrets
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken
from fastapi import Request, Response

from src.core.settings import get_settings

COOKIE = "travelbrain_sid"
COOKIE_AGE = 365 * 86400
KEY_COOKIE = "travelbrain_key"
KEY_TTL = 12 * 3600


@lru_cache
def _cipher() -> Fernet:
    secret = get_settings().session_secret
    raw = secret.get_secret_value().encode() if secret else secrets.token_bytes(32)
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(raw).digest()))


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    settings = get_settings()
    cross_site = bool(settings.cors_origin_list)
    response.set_cookie(
        name, value, max_age=max_age, httponly=True,
        samesite="none" if cross_site else "lax",
        secure=settings.cookie_secure or cross_site,
    )  # fmt: skip


def read_key(request: Request) -> str | None:
    """The visitor's own Groq key, if they saved one less than KEY_TTL ago."""
    try:
        return _cipher().decrypt(request.cookies.get(KEY_COOKIE, ""), ttl=KEY_TTL).decode()
    except InvalidToken:
        return None


def save_key(response: Response, key: str) -> None:
    _set_cookie(response, KEY_COOKIE, _cipher().encrypt(key.encode()).decode(), KEY_TTL)


def forget_key(response: Response) -> None:
    _set_cookie(response, KEY_COOKIE, "", 0)


def owner_of(request: Request, response: Response) -> str:
    """FastAPI dependency: identify the browser, creating a session on first contact."""
    sid = request.cookies.get(COOKIE)
    if not sid or len(sid) < 32:
        sid = secrets.token_urlsafe(32)
        _set_cookie(response, COOKIE, sid, COOKIE_AGE)
    return hashlib.sha256(sid.encode()).hexdigest()


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy_headers:
        # The last hop is the one our own proxy added; earlier ones can be forged.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"

"""
Anonymous browser sessions.

The cookie identifies who owns a trip. Only its hash is stored, so a database
leak cannot be replayed as a login. A Groq key typed into Settings stays in
process memory and is never written anywhere.
"""

import hashlib
import secrets
import time

from fastapi import Request, Response
from pydantic import SecretStr

from src.core.settings import get_settings

COOKIE = "travelbrain_sid"
COOKIE_AGE = 365 * 86400
KEY_TTL = 12 * 3600
MAX_KEYS = 1000


class KeyStore:
    def __init__(self):
        self._keys: dict[str, tuple[SecretStr, float]] = {}

    def get(self, owner: str) -> str | None:
        key, expires = self._keys.get(owner, (None, 0.0))
        if key is None or expires < time.time():
            self._keys.pop(owner, None)
            return None
        return key.get_secret_value()

    def set(self, owner: str, key: str) -> None:
        now = time.time()
        self._keys = {o: v for o, v in self._keys.items() if v[1] > now}
        if len(self._keys) >= MAX_KEYS:
            self._keys.pop(min(self._keys, key=lambda o: self._keys[o][1]))
        self._keys[owner] = (SecretStr(key), now + KEY_TTL)

    def clear(self, owner: str) -> None:
        self._keys.pop(owner, None)


def owner_of(request: Request, response: Response) -> str:
    """FastAPI dependency: identify the browser, creating a session on first contact."""
    sid = request.cookies.get(COOKIE)
    if not sid or len(sid) < 32:
        sid = secrets.token_urlsafe(32)
        settings = get_settings()
        cross_site = bool(settings.cors_origin_list)
        response.set_cookie(
            COOKIE, sid, max_age=COOKIE_AGE, httponly=True,
            samesite="none" if cross_site else "lax",
            secure=settings.cookie_secure or cross_site,
        )  # fmt: skip
    return hashlib.sha256(sid.encode()).hexdigest()


def client_ip(request: Request) -> str:
    if get_settings().trust_proxy_headers:
        # The last hop is the one our own proxy added; earlier ones can be forged.
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[-1].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"

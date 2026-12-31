"""
Shared cache and rate-limit counters.

Uses Redis when configured, otherwise the app's Postgres, otherwise nothing.
It is only ever an optimisation: when the store is down, everything still works.
"""

import hashlib
import json
import logging
import random
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import redis.asyncio as redis
from psycopg_pool import AsyncConnectionPool

log = logging.getLogger(__name__)

HOUR, DAY = 3600, 86400
_RETRY_AFTER = 30

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache_entries (
    key text PRIMARY KEY, value text NOT NULL, expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS counters (
    key text PRIMARY KEY, n integer NOT NULL, expires_at timestamptz NOT NULL
);
"""


class Store(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def put(self, key: str, value: str, ttl: int) -> None: ...
    async def count(self, key: str, ttl: int) -> int: ...
    async def ping(self) -> None: ...
    async def close(self) -> None: ...


class RedisStore:
    def __init__(self, url: str):
        self._client = redis.from_url(
            url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2
        )

    async def get(self, key):
        return await self._client.get(key)

    async def put(self, key, value, ttl):
        await self._client.setex(key, ttl, value)

    async def count(self, key, ttl):
        async with self._client.pipeline(transaction=True) as pipe:
            n, _ = await pipe.incr(key).expire(key, ttl).execute()
        return n

    async def ping(self):
        await self._client.ping()

    async def close(self):
        await self._client.aclose()


class PostgresStore:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def _one(self, sql: str, args: tuple = ()) -> dict | None:
        async with self._pool.connection(timeout=5) as conn:
            cursor = await conn.execute(sql, args)
            return await cursor.fetchone() if cursor.description else None

    async def get(self, key):
        row = await self._one(
            "SELECT value FROM cache_entries WHERE key = %s AND expires_at > now()", (key,)
        )
        return row["value"] if row else None

    async def put(self, key, value, ttl):
        await self._one(
            """INSERT INTO cache_entries VALUES (%s, %s, now() + make_interval(secs => %s))
               ON CONFLICT (key) DO UPDATE SET value = excluded.value, expires_at = excluded.expires_at""",
            (key, value, ttl),
        )
        if random.random() < 0.02:  # Postgres has no expiry of its own
            await self._one("DELETE FROM cache_entries WHERE expires_at < now()")
            await self._one("DELETE FROM counters WHERE expires_at < now()")

    async def count(self, key, ttl):
        row = await self._one(
            """INSERT INTO counters VALUES (%s, 1, now() + make_interval(secs => %s))
               ON CONFLICT (key) DO UPDATE SET n = counters.n + 1 RETURNING n""",
            (key, ttl),
        )
        return row["n"]

    async def ping(self):
        await self._one("SELECT 1")

    async def close(self):
        pass  # the pool belongs to the app


class Cache:
    def __init__(self, store: Store | None):
        self._store = store
        self._down_until = 0.0
        self._local: dict[str, int] = {}

    @property
    def _usable(self) -> bool:
        return self._store is not None and time.monotonic() >= self._down_until

    def _mark_down(self, error: Exception) -> None:
        self._down_until = time.monotonic() + _RETRY_AFTER
        log.warning("Cache unavailable, continuing without it: %s", type(error).__name__)

    async def remember(
        self, name: str, args: Any, ttl: int, load: Callable[[], Awaitable[Any]]
    ) -> Any:
        """Return the cached JSON value, or load and store it. Errors are never cached."""
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()
        key = f"travelbrain:v2:{name}:{digest[:32]}"
        if self._usable:
            try:
                if (hit := await self._store.get(key)) is not None:
                    return json.loads(hit)
            except Exception as error:
                self._mark_down(error)
        value = await load()
        if self._usable:
            try:
                await self._store.put(key, json.dumps(value), ttl)
            except Exception as error:
                self._mark_down(error)
        return value

    async def allow(self, bucket: str, limit: int, window: int) -> bool:
        """Fixed-window limit, shared through the store, per-process without one."""
        key = f"travelbrain:v2:rate:{bucket}:{int(time.time()) // window}"
        if self._usable:
            try:
                return await self._store.count(key, window) <= limit
            except Exception as error:
                self._mark_down(error)
        if len(self._local) > 10_000:
            self._local.clear()
        self._local[key] = self._local.get(key, 0) + 1
        return self._local[key] <= limit

    async def ping(self) -> bool:
        if self._store is None:
            return False
        try:
            await self._store.ping()
        except Exception:
            return False
        return True

    async def close(self) -> None:
        if self._store:
            await self._store.close()

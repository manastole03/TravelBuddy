"""Redis as a pure optimisation: when it is down, everything still works."""

import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

import redis.asyncio as redis

log = logging.getLogger(__name__)

HOUR, DAY = 3600, 86400
_RETRY_AFTER = 30


class Cache:
    def __init__(self, url: str | None):
        self._client = (
            redis.from_url(url, decode_responses=True, socket_connect_timeout=2, socket_timeout=2)
            if url
            else None
        )
        self._down_until = 0.0
        self._memory_hits: dict[str, list[float]] = {}

    @property
    def _usable(self) -> bool:
        return self._client is not None and time.monotonic() >= self._down_until

    def _mark_down(self, error: Exception) -> None:
        self._down_until = time.monotonic() + _RETRY_AFTER
        log.warning("Redis unavailable, continuing without it: %s", error)

    async def remember(
        self, name: str, args: Any, ttl: int, load: Callable[[], Awaitable[Any]]
    ) -> Any:
        """Return the cached JSON value, or load and store it. Errors are never cached."""
        digest = hashlib.sha256(json.dumps(args, sort_keys=True, default=str).encode()).hexdigest()
        key = f"travelbrain:v2:{name}:{digest[:32]}"
        if self._usable:
            try:
                if (hit := await self._client.get(key)) is not None:
                    return json.loads(hit)
            except (redis.RedisError, ValueError) as error:
                self._mark_down(error)
        value = await load()
        if self._usable:
            try:
                await self._client.setex(key, ttl, json.dumps(value))
            except redis.RedisError as error:
                self._mark_down(error)
        return value

    async def allow(self, bucket: str, limit: int, window: int) -> bool:
        """Fixed-window rate limit, shared through Redis, per-process without it."""
        if self._usable:
            key = f"travelbrain:v2:rate:{bucket}:{int(time.time()) // window}"
            try:
                async with self._client.pipeline(transaction=True) as pipe:
                    count, _ = await pipe.incr(key).expire(key, window).execute()
                return count <= limit
            except redis.RedisError as error:
                self._mark_down(error)
        now = time.monotonic()
        if len(self._memory_hits) > 10_000:
            self._memory_hits.clear()
        hits = [t for t in self._memory_hits.get(bucket, []) if now - t < window]
        hits.append(now)
        self._memory_hits[bucket] = hits
        return len(hits) <= limit

    async def ping(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(await self._client.ping())
        except redis.RedisError:
            return False

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()

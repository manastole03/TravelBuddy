"""Saved trips. Every read and write is scoped to the owner, except shared links."""

import copy
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id          text PRIMARY KEY,
    owner       text NOT NULL,
    title       text NOT NULL,
    snapshot    jsonb NOT NULL DEFAULT '{}',
    share_token text UNIQUE,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS trips_owner_updated ON trips (owner, updated_at DESC);
ALTER TABLE trips ADD COLUMN IF NOT EXISTS running_until timestamptz;
ALTER TABLE trips ADD COLUMN IF NOT EXISTS stop_requested boolean NOT NULL DEFAULT false;
"""


class TripStore(Protocol):
    async def create(self, id: str, owner: str, title: str) -> None: ...
    async def save(self, id: str, title: str | None, snapshot: dict) -> None: ...
    async def get(self, id: str, owner: str) -> dict | None: ...
    async def list(self, owner: str) -> list[dict]: ...
    async def delete(self, id: str, owner: str) -> bool: ...
    async def set_shared(self, id: str, owner: str, shared: bool) -> str | None: ...
    async def by_token(self, token: str) -> dict | None: ...

    # One run per trip, across every server. A claim lapses by itself if its server dies.
    async def claim(self, id: str, seconds: int) -> bool: ...
    async def release(self, id: str) -> None: ...
    async def request_stop(self, id: str, owner: str) -> bool: ...
    async def stop_requested(self, id: str) -> bool: ...


class PostgresTrips:
    def __init__(self, pool: AsyncConnectionPool):
        self._pool = pool

    async def _run(self, sql: str, args: tuple | None = None, fetch: str | None = None) -> Any:
        async with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cursor:
            await cursor.execute(sql, args)
            if fetch == "one":
                return await cursor.fetchone()
            return await cursor.fetchall() if fetch == "all" else cursor.rowcount

    async def create(self, id, owner, title):
        await self._run("INSERT INTO trips (id, owner, title) VALUES (%s, %s, %s)", (id, owner, title))

    async def save(self, id, title, snapshot):
        await self._run(
            "UPDATE trips SET title = COALESCE(%s, title), snapshot = %s, updated_at = now() WHERE id = %s",
            (title, Jsonb(snapshot), id),
        )

    async def get(self, id, owner):
        return await self._run("SELECT * FROM trips WHERE id = %s AND owner = %s", (id, owner), "one")

    async def list(self, owner):
        return await self._run(
            """SELECT id, title, updated_at, share_token IS NOT NULL AS shared,
                      snapshot #>> '{plan,brief,start_date}' AS start_date,
                      (snapshot #>> '{plan,brief,days}')::int AS days
               FROM trips WHERE owner = %s ORDER BY updated_at DESC LIMIT 100""",
            (owner,),
            "all",
        )

    async def delete(self, id, owner):
        return bool(await self._run("DELETE FROM trips WHERE id = %s AND owner = %s", (id, owner)))

    async def set_shared(self, id, owner, shared):
        row = await self._run(
            """UPDATE trips SET share_token = CASE WHEN %s THEN COALESCE(share_token, %s) END
               WHERE id = %s AND owner = %s RETURNING share_token""",
            (shared, secrets.token_urlsafe(18), id, owner),
            "one",
        )
        return row["share_token"] if row else None

    async def by_token(self, token):
        return await self._run("SELECT * FROM trips WHERE share_token = %s", (token,), "one")

    async def claim(self, id, seconds):
        return bool(
            await self._run(
                """UPDATE trips SET running_until = now() + make_interval(secs => %s), stop_requested = false
                   WHERE id = %s AND (running_until IS NULL OR running_until < now())""",
                (seconds, id),
            )
        )

    async def release(self, id):
        await self._run("UPDATE trips SET running_until = NULL WHERE id = %s", (id,))

    async def request_stop(self, id, owner):
        return bool(
            await self._run(
                "UPDATE trips SET stop_requested = true WHERE id = %s AND owner = %s", (id, owner)
            )
        )

    async def stop_requested(self, id):
        row = await self._run("SELECT stop_requested FROM trips WHERE id = %s", (id,), "one")
        return bool(row and row["stop_requested"])


def is_running(row: dict) -> bool:
    return row["running_until"] is not None and row["running_until"] > datetime.now(UTC)


class MemoryTrips:
    """Used when DATABASE_URL is not set. Trips last until the server restarts."""

    def __init__(self):
        self._rows: dict[str, dict] = {}

    def _owned(self, id, owner):
        row = self._rows.get(id)
        return row if row and row["owner"] == owner else None

    async def create(self, id, owner, title):
        now = datetime.now(UTC)
        self._rows[id] = {
            "id": id, "owner": owner, "title": title, "snapshot": {}, "share_token": None,
            "created_at": now, "updated_at": now, "running_until": None, "stop_requested": False,
        }  # fmt: skip

    async def save(self, id, title, snapshot):
        if row := self._rows.get(id):
            row.update(
                title=title or row["title"], snapshot=copy.deepcopy(snapshot),
                updated_at=datetime.now(UTC),
            )  # fmt: skip

    async def get(self, id, owner):
        return self._owned(id, owner)

    async def list(self, owner):
        rows = [r for r in self._rows.values() if r["owner"] == owner]
        return [
            {
                "id": r["id"], "title": r["title"], "updated_at": r["updated_at"],
                "shared": r["share_token"] is not None,
                "start_date": ((r["snapshot"].get("plan") or {}).get("brief") or {}).get("start_date"),
                "days": ((r["snapshot"].get("plan") or {}).get("brief") or {}).get("days"),
            }
            for r in sorted(rows, key=lambda r: r["updated_at"], reverse=True)
        ]  # fmt: skip

    async def delete(self, id, owner):
        return bool(self._owned(id, owner) and self._rows.pop(id))

    async def set_shared(self, id, owner, shared):
        row = self._owned(id, owner)
        if not row:
            return None
        row["share_token"] = (row["share_token"] or secrets.token_urlsafe(18)) if shared else None
        return row["share_token"]

    async def by_token(self, token):
        return next((r for r in self._rows.values() if r["share_token"] == token), None)

    async def claim(self, id, seconds):
        row = self._rows.get(id)
        if not row or is_running(row):
            return False
        row.update(running_until=datetime.now(UTC) + timedelta(seconds=seconds), stop_requested=False)
        return True

    async def release(self, id):
        if row := self._rows.get(id):
            row["running_until"] = None

    async def request_stop(self, id, owner):
        row = self._owned(id, owner)
        if row:
            row["stop_requested"] = True
        return row is not None

    async def stop_requested(self, id):
        return bool(self._rows.get(id, {}).get("stop_requested"))

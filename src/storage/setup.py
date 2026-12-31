"""
Create or upgrade the tables.

The app does this on startup unless AUTO_MIGRATE=false. Serverless hosts should
turn that off and run it once per release instead:

    DATABASE_URL=... uv run python -m src.storage.setup
"""

import asyncio

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from src.core import cache
from src.core.settings import get_settings
from src.storage import trips


def make_pool(dsn: str) -> AsyncConnectionPool:
    return AsyncConnectionPool(
        dsn,
        min_size=0,
        max_size=get_settings().database_pool_size,
        open=False,
        check=AsyncConnectionPool.check_connection,
        # No prepared statements, so transaction poolers such as Neon's and PgBouncer work.
        kwargs={"autocommit": True, "prepare_threshold": None, "row_factory": dict_row},
    )


async def create_tables(pool: AsyncConnectionPool) -> None:
    await AsyncPostgresSaver(pool).setup()
    async with pool.connection() as conn:
        for statement in filter(str.strip, (trips.SCHEMA + cache.SCHEMA).split(";")):
            await conn.execute(statement)


async def main() -> None:
    dsn = get_settings().database_dsn
    if not dsn:
        raise SystemExit("Set DATABASE_URL first.")
    async with make_pool(dsn) as pool:
        await create_tables(pool)
    print("Tables are ready.")


if __name__ == "__main__":
    asyncio.run(main())

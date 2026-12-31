"""Application entry point: wiring, security headers and static files."""

import logging
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from src.agents.graph import build_graph
from src.api.routes import router
from src.api.runs import Runner
from src.api.sessions import KeyStore
from src.core.cache import Cache
from src.core.logging import configure_logging, request_id
from src.core.settings import get_settings
from src.services.http import Web, make_client
from src.storage.trips import MemoryTrips, PostgresTrips

log = logging.getLogger("travelbrain")
DIST = Path(__file__).resolve().parent / "web" / "dist"

CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "img-src 'self' data: blob: https://*.wikimedia.org https://tiles.openfreemap.org",
        "connect-src 'self' https://tiles.openfreemap.org",
        "style-src 'self' 'unsafe-inline'",
        "worker-src 'self' blob:",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
        "form-action 'self'",
    ]
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    cache = Cache(settings.redis_url if settings.cache_enabled else None)
    client = make_client()
    pool = None
    if dsn := settings.database_dsn:
        pool = AsyncConnectionPool(
            dsn,
            min_size=1,
            max_size=10,
            open=False,
            check=AsyncConnectionPool.check_connection,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
        )
        await pool.open(wait=True, timeout=20)
        checkpointer, trips = AsyncPostgresSaver(pool), PostgresTrips(pool)
        await checkpointer.setup()
        await trips.setup()
    else:
        log.warning("DATABASE_URL is not set: trips will be lost when the server restarts")
        checkpointer, trips = InMemorySaver(), MemoryTrips()

    app.state.web = Web(client, cache)
    app.state.checkpointer, app.state.trips, app.state.pool = checkpointer, trips, pool
    app.state.persistent = pool is not None
    app.state.keys = KeyStore()
    app.state.runner = Runner(build_graph(checkpointer), trips)
    log.info("Ready (database=%s, redis=%s)", bool(pool), await cache.ping())
    try:
        yield
    finally:
        await client.aclose()
        await cache.close()
        if pool:
            await pool.close()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    app = FastAPI(title="TravelBrain", version="2.0.0", lifespan=lifespan)

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "DELETE"],
            allow_headers=["Content-Type"],
        )

    @app.middleware("http")
    async def harden(request: Request, call_next):
        request_id.set(uuid.uuid4().hex[:8])
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id.get()
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        if not request.url.path.startswith(("/docs", "/openapi")):
            response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
        return response

    @app.exception_handler(Exception)
    async def unexpected(request: Request, error: Exception):
        log.exception("Unhandled error on %s", request.url.path, exc_info=error)
        return JSONResponse({"detail": "Something went wrong on our side."}, 500)

    app.include_router(router)

    @app.api_route("/health", methods=["GET", "HEAD"])
    async def health(request: Request):
        """Liveness plus dependency state. Only a broken database makes it unhealthy."""
        database = "not configured"
        if pool := request.app.state.pool:
            try:
                async with pool.connection(timeout=3) as conn:
                    await conn.execute("SELECT 1")
                database = "ok"
            except Exception:
                database = "unavailable"
        cache = "ok" if await request.app.state.web.cache.ping() else "unavailable"
        healthy = database != "unavailable"
        return JSONResponse(
            {"status": "ok" if healthy else "degraded", "database": database, "cache": cache},
            200 if healthy else 503,
        )

    if DIST.exists():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.api_route("/{path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    async def web_app(path: str):
        """Serve the built frontend; its router handles /t/... and /s/... pages."""
        if path.startswith("api/"):
            return JSONResponse({"detail": "Not found"}, 404)
        if path in ("favicon.svg", "sample.json") and (DIST / path).is_file():
            return FileResponse(DIST / path)
        index = DIST / "index.html"
        if not index.is_file():
            return JSONResponse(
                {"detail": "Frontend not built. Run: cd web && npm install && npm run build"}, 503
            )
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


app = create_app()

if __name__ == "__main__":
    options = get_settings()
    uvicorn.run(
        "app:app",
        host=options.host,
        port=options.port,
        reload=options.reload,
        reload_dirs=["src"] if options.reload else None,
        timeout_graceful_shutdown=5,
    )

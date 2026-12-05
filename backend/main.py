"""UniFinOps API (academic prototype, SYNTHETIC data only)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import FastAPI, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text

from backend.api.routes import router
from backend.config import get_settings
from backend.db.session import probe_engine
from backend.logging_setup import configure_logging
from backend.observability import ObservabilityMiddleware, metrics_payload


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    # Sync endpoints run in AnyIO's thread pool. Keep it larger than the admission limit so an
    # admitted request never waits for a thread while holding a DB connection.
    limiter = anyio.to_thread.current_default_thread_limiter()
    limiter.total_tokens = max(40, get_settings().inflight_limit + 8)
    yield


settings = get_settings()
configure_logging(settings.log_level)  # JSON lines with ts, level, logger, correlation_id
app = FastAPI(
    title="UniFinOps API",
    version="0.1.0",
    description="Academic prototype for auditable university finance workflows. SYNTHETIC data "
    "only. No endpoint can pay, transfer money, or change vendor bank details.",
    lifespan=lifespan,
)
app.include_router(router)
app.add_middleware(
    ObservabilityMiddleware,
    max_inflight=settings.inflight_limit,
    admission_timeout=settings.api_admission_timeout_s,
    max_body=settings.max_request_bytes,
)


@app.get("/health", tags=["system"])
def health() -> dict[str, str]:
    """Return a lightweight process health response."""
    return {"status": "ok", "service": "unifinops-api"}


@app.get("/health/live", tags=["system"])
async def live() -> dict[str, str]:
    """Liveness: the process and its event loop respond. Never touches the database."""
    return {"status": "alive"}


@app.get("/health/ready", tags=["system"])
def ready() -> JSONResponse:
    """Readiness: PostgreSQL answers within ~2 s. 503 takes the replica out of rotation."""
    try:
        with probe_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        return JSONResponse(
            {"status": "not_ready", "database": type(exc).__name__}, status_code=503
        )
    return JSONResponse({"status": "ready", "database": "ok"})


@app.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Prometheus metrics (internal network only; no ids, tokens, prompts or document text)."""
    if not get_settings().metrics_enabled:
        return Response(status_code=404)
    return Response(metrics_payload(probe_engine), media_type="text/plain; version=0.0.4")

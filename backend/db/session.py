"""Engine and session factory. All queries go through the ORM or bound parameters."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache
from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry, NullPool, QueuePool

from backend.config import Settings, get_settings
from backend.observability import DB_POOL_EVENTS, DB_POOL_WAIT, install_pool_metrics


class TimedQueuePool(QueuePool):
    """QueuePool that records how long each checkout waited and counts pool timeouts. Timing
    happens only when a connection is actually needed (sessions stay lazy)."""

    def _do_get(self) -> ConnectionPoolEntry:
        started = time.perf_counter()
        try:
            return super()._do_get()
        except PoolTimeout:
            DB_POOL_EVENTS.labels("timeout").inc()
            raise
        finally:
            DB_POOL_WAIT.observe(time.perf_counter() - started)


def engine_options(settings: Settings) -> dict[str, Any]:
    """Pool and server-side guard options for one process (validated in Settings)."""
    options = []
    if settings.db_statement_timeout_ms:
        options.append(f"-c statement_timeout={settings.db_statement_timeout_ms}")
    if settings.db_idle_in_transaction_timeout_ms:
        options.append(
            f"-c idle_in_transaction_session_timeout={settings.db_idle_in_transaction_timeout_ms}"
        )
    kwargs: dict[str, Any] = {
        "poolclass": TimedQueuePool,
        "pool_size": settings.db_pool_size,
        "max_overflow": settings.db_max_overflow,
        "pool_timeout": settings.db_pool_timeout_s,
        "pool_recycle": settings.db_pool_recycle_s,
        "pool_pre_ping": settings.db_pool_pre_ping,
    }
    if options:
        kwargs["connect_args"] = {"options": " ".join(options)}
    return kwargs


def get_engine(url: str | None = None) -> Engine:
    """One engine (one pool) per database URL per process: get_engine() and get_engine(None) and
    get_engine(<configured url>) all return the same engine, so the pool budget is not doubled."""
    return _engine(url or get_settings().database_url)


@lru_cache(maxsize=4)
def _engine(url: str) -> Engine:
    engine = create_engine(url, **engine_options(get_settings()))
    install_pool_metrics(engine)
    return engine


@lru_cache(maxsize=1)
def probe_engine() -> Engine:
    """Unpooled engine with a 2 s connect and statement timeout, for readiness probes and the
    queue-depth metrics. It never waits behind busy request connections and opens at most one
    short connection per probe or scrape (counted in the admin reserve)."""
    return create_engine(
        get_settings().database_url,
        poolclass=NullPool,
        connect_args={"connect_timeout": 2, "options": "-c statement_timeout=2000"},
    )


@contextmanager
def session_scope(url: str | None = None) -> Iterator[Session]:
    """One transaction: commit on success, roll back on any error."""
    factory = sessionmaker(bind=get_engine(url), expire_on_commit=False)
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

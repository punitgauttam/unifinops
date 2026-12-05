"""Application settings from environment variables (never from committed secrets)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "local"
    log_level: str = "INFO"
    database_url: str = "postgresql+psycopg://unifinops:unifinops_dev@127.0.0.1:5432/unifinops"
    synthetic_data_dir: Path = REPO_ROOT / "data" / "synthetic"
    policy_config_path: Path = REPO_ROOT / "config" / "policy_thresholds.yaml"
    document_storage_path: Path = REPO_ROOT / "data" / "uploads"
    # "file": local folder (one process or a genuinely shared volume); "postgres": stored in the
    # database in the same transaction as the run/job that references it (shared by all replicas).
    document_store: Literal["file", "postgres"] = "file"

    # ---- database pool (per process). See connection_budget() for the fleet-wide total. --------
    db_pool_size: int = Field(default=5, ge=1, le=100)
    db_max_overflow: int = Field(default=5, ge=0, le=100)
    db_pool_timeout_s: float = Field(default=10.0, gt=0, le=120)
    db_pool_recycle_s: int = Field(default=1800, ge=-1)
    db_pool_pre_ping: bool = True
    # Server-side guards set on every connection; 0 disables. The idle-in-transaction limit must
    # exceed the workflow time budget while a workflow holds its transaction (inline or worker).
    db_statement_timeout_ms: int = Field(default=30000, ge=0)
    db_idle_in_transaction_timeout_ms: int = Field(default=0, ge=0)

    # ---- API process ------------------------------------------------------------------------
    # Requests admitted at once per process. Defaults to the pool capacity so a request that is
    # admitted can always get a connection (avoids the thread-pool/connection-pool deadlock).
    api_max_inflight: int | None = Field(default=None, ge=1, le=1000)
    api_admission_timeout_s: float = Field(default=5.0, gt=0, le=60)
    max_request_bytes: int = Field(default=6 * 1024 * 1024, ge=1024)
    metrics_enabled: bool = True

    # ---- workflow execution -------------------------------------------------------------------
    # inline: the HTTP request runs the workflow (development, tests, the demo).
    # queued: the request stores a durable job and returns 202; workers run it (scale profile).
    workflow_execution_mode: Literal["inline", "queued"] = "inline"
    queue_max_depth: int = Field(default=1000, ge=1)
    queue_max_per_user: int = Field(default=20, ge=1)
    job_max_attempts: int = Field(default=3, ge=1, le=10)
    job_lease_s: float = Field(default=300.0, gt=0)
    job_retry_base_s: float = Field(default=2.0, gt=0)
    worker_concurrency: int = Field(default=2, ge=1, le=64)
    worker_poll_interval_s: float = Field(default=0.5, gt=0)

    @model_validator(mode="after")
    def _check_pool(self) -> Settings:
        if self.document_store == "file" and self.workflow_execution_mode == "queued":
            # Workers may run on other hosts; a local folder is not shared between replicas.
            raise ValueError("queued execution needs DOCUMENT_STORE=postgres (a shared store)")
        return self

    @property
    def pool_capacity(self) -> int:
        return self.db_pool_size + self.db_max_overflow

    @property
    def inflight_limit(self) -> int:
        return self.api_max_inflight or self.pool_capacity


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def connection_budget(
    *,
    api_replicas: int,
    api_workers: int,
    api_pool_capacity: int,
    worker_replicas: int,
    worker_concurrency: int,
    worker_pool_capacity: int,
    admin_reserve: int = 5,
) -> int:
    """Worst-case PostgreSQL connections for a deployment.

    Each API process can open pool_size + max_overflow connections. Each worker process opens at
    most min(concurrency + 1, its pool capacity): one per job thread plus the claim/reaper loop.
    The admin reserve covers migrations, psql, and monitoring. Keep the total below the server's
    max_connections (or PgBouncer's pool) with headroom."""
    for name, value in (("api_replicas", api_replicas), ("api_workers", api_workers),
                        ("worker_replicas", worker_replicas)):  # fmt: skip
        if value < 0:
            raise ValueError(f"{name} must be >= 0")
    if min(api_pool_capacity, worker_concurrency, worker_pool_capacity, admin_reserve + 1) < 1:
        raise ValueError("capacities must be positive")
    api = api_replicas * api_workers * api_pool_capacity
    workers = worker_replicas * min(worker_concurrency + 1, worker_pool_capacity)
    return api + workers + admin_reserve

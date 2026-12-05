"""DB pool settings are validated, applied to the engine, and the fleet connection budget adds up."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from backend.config import Settings, connection_budget
from backend.db.session import engine_options


def test_defaults_are_conservative_and_admission_matches_pool() -> None:
    s = Settings()
    assert (s.db_pool_size, s.db_max_overflow) == (5, 5)
    assert s.pool_capacity == 10
    assert s.inflight_limit == 10  # admitted requests can always get a connection
    assert s.workflow_execution_mode == "inline"


@pytest.mark.parametrize(
    "field,value",
    [("db_pool_size", 0), ("db_pool_size", 101), ("db_max_overflow", -1),
     ("db_pool_timeout_s", 0), ("db_statement_timeout_ms", -5), ("worker_concurrency", 0),
     ("job_max_attempts", 0), ("queue_max_depth", 0), ("api_max_inflight", 0)],
)  # fmt: skip
def test_out_of_range_pool_and_queue_settings_are_rejected(field: str, value: float) -> None:
    with pytest.raises(ValidationError):
        Settings(**{field: value})


def test_queued_mode_requires_a_shared_document_store() -> None:
    with pytest.raises(ValidationError, match="DOCUMENT_STORE=postgres"):
        Settings(workflow_execution_mode="queued", document_store="file")
    assert Settings(workflow_execution_mode="queued", document_store="postgres").pool_capacity


def test_pool_settings_come_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DB_POOL_SIZE", "8")
    monkeypatch.setenv("DB_MAX_OVERFLOW", "2")
    monkeypatch.setenv("API_MAX_INFLIGHT", "6")
    s = Settings()
    assert (s.pool_capacity, s.inflight_limit) == (10, 6)


def test_engine_options_carry_pool_and_server_side_timeouts() -> None:
    s = Settings(db_pool_size=7, db_max_overflow=3, db_pool_timeout_s=4,
                 db_statement_timeout_ms=15000, db_idle_in_transaction_timeout_ms=200000)  # fmt: skip
    opts = engine_options(s)
    assert (opts["pool_size"], opts["max_overflow"], opts["pool_timeout"]) == (7, 3, 4)
    assert opts["pool_pre_ping"] is True
    assert "statement_timeout=15000" in opts["connect_args"]["options"]
    assert "idle_in_transaction_session_timeout=200000" in opts["connect_args"]["options"]
    assert "connect_args" not in engine_options(Settings(db_statement_timeout_ms=0))


def test_connection_budget_formula() -> None:
    # 3 API replicas x 2 workers x 10 + 4 worker replicas x min(2 + 1, 10) + 5 reserve
    total = connection_budget(api_replicas=3, api_workers=2, api_pool_capacity=10,
                              worker_replicas=4, worker_concurrency=2, worker_pool_capacity=10)  # fmt: skip
    assert total == 60 + 12 + 5
    # A worker never needs more than its pool, even with high concurrency.
    assert connection_budget(api_replicas=0, api_workers=0, api_pool_capacity=1, worker_replicas=1,
                             worker_concurrency=50, worker_pool_capacity=10, admin_reserve=0) == 10  # fmt: skip


def test_compose_scale_profile_fits_postgres_default_max_connections() -> None:
    # docker-compose.yml "scale" profile: 1 API replica x 2 processes x (5 + 5), 1 worker x 4 threads.
    total = connection_budget(api_replicas=1, api_workers=2, api_pool_capacity=10,
                              worker_replicas=1, worker_concurrency=4, worker_pool_capacity=10)  # fmt: skip
    assert total <= 100 - 20  # PostgreSQL default max_connections=100, keep >= 20 headroom


def test_connection_budget_rejects_nonsense() -> None:
    with pytest.raises(ValueError):
        connection_budget(api_replicas=-1, api_workers=1, api_pool_capacity=1, worker_replicas=0,
                          worker_concurrency=1, worker_pool_capacity=1)  # fmt: skip

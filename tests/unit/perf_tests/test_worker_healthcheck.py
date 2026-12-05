"""The container health check must stay cheap: it may not import the worker, agents, LiteLLM or
SQLAlchemy (a slow check outlives Docker's timeout and timed-out checks pile up)."""

from __future__ import annotations

import subprocess  # nosec B404 - fixed interpreter command
import sys
import time
from pathlib import Path

from workflows import healthcheck, worker

HEAVY = ("backend", "agents", "rag", "ml", "sqlalchemy", "litellm", "pydantic", "fastapi")


def test_healthcheck_imports_only_the_standard_library() -> None:
    code = (
        "import sys, workflows.healthcheck; "
        f"print(','.join(m for m in sys.modules if m.split('.')[0] in {HEAVY!r}))"
    )
    out = subprocess.run(  # nosec B603
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    )
    assert out.stdout.strip() == ""


def test_heartbeat_freshness(tmp_path: Path) -> None:
    beat = tmp_path / "hb"
    assert healthcheck.healthy(path=beat) is False  # missing file
    beat.write_text("not a number", encoding="utf-8")
    assert healthcheck.healthy(path=beat) is False
    beat.write_text(str(time.time()), encoding="utf-8")
    assert healthcheck.healthy(path=beat) is True
    beat.write_text(str(time.time() - 120), encoding="utf-8")
    assert healthcheck.healthy(path=beat) is False


def test_worker_writes_the_file_the_check_reads() -> None:
    assert worker.HEARTBEAT == healthcheck.HEARTBEAT
    assert worker.healthy is healthcheck.healthy  # `--check` keeps working

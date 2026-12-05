"""Worker liveness check that imports nothing heavy (standard library only).

    /app/.venv/bin/python -m workflows.healthcheck   # exit 0 if the worker heartbeat is fresh

Container health checks run this every few seconds. It must start in milliseconds even when the
host is busy: importing the worker module (agents, LiteLLM, SQLAlchemy) can take longer than the
check timeout under CPU load, and Docker does not kill a timed-out check process, so slow checks
pile up and exhaust memory. Keep this module free of project imports.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

HEARTBEAT = Path(os.environ.get("WORKER_HEARTBEAT_FILE", "/tmp/unifinops-worker.heartbeat"))  # noqa: S108 # nosec B108
MAX_AGE_S = 30.0


def healthy(max_age_s: float = MAX_AGE_S, path: Path | None = None) -> bool:
    try:
        beat = float((path or HEARTBEAT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return time.time() - beat < max_age_s


if __name__ == "__main__":
    sys.exit(0 if healthy() else 1)

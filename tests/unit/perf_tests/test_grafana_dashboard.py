"""Every Grafana panel queries metrics this code actually exports (no dead panels)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from prometheus_client import REGISTRY

import backend.observability  # noqa: F401 - registers the metrics

DASHBOARD = (
    Path(__file__).resolve().parents[3] / "deploy/observability/grafana/dashboards/unifinops.json"
)
# Collected from PostgreSQL at scrape time (QueueCollector), and the default process collector.
SCRAPE_TIME = {"unifinops_queue_jobs", "unifinops_queue_oldest_queued_age_seconds",
               "process_cpu_seconds_total", "process_resident_memory_bytes"}  # fmt: skip


def exported() -> set[str]:
    names = set(SCRAPE_TIME)
    for family in REGISTRY.collect():
        names.add(family.name)
        for suffix in ("_total", "_bucket", "_count", "_sum", "_created"):
            names.add(family.name + suffix)
    return names


def test_every_panel_uses_exported_metrics() -> None:
    panels = json.loads(DASHBOARD.read_text("utf-8"))["panels"]
    assert len(panels) >= 16 and len({p["id"] for p in panels}) == len(panels)
    known = exported()
    for panel in panels:
        for target in panel["targets"]:
            for name in re.findall(r"\b((?:unifinops|process)_[a-z0-9_]+)", target["expr"]):
                assert name in known, f"panel {panel['title']!r} queries unknown metric {name}"

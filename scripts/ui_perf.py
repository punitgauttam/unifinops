"""Measure Streamlit dashboard page times and the API calls each page makes (SYNTHETIC data).

Prerequisite: a running, seeded API (for example `make stack` or `make stack-replicas`) that no other
client is using while this runs, so the /metrics deltas belong to the dashboard alone.

    uv run --group demo python scripts/ui_perf.py --api http://127.0.0.1:8000 --repeats 3

It starts the dashboard on a local port, drives the installed Chrome through Playwright (no browser
download), and for every page records:
- cold time: sidebar click until Streamlit finishes the rerun, after the 5 s data cache expired;
- warm time: away to another page and straight back, inside the cache TTL (cached reads);
- API requests the rerun caused, by route template, from the API's own /metrics counter.
Writes reports/performance/ui_perf.json. Timings are this machine's, under no other load.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import subprocess  # nosec B404 - starts our own dashboard with fixed arguments
import sys
import time
from pathlib import Path
from typing import Any

import httpx
from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from frontend.streamlit_app import PAGES  # noqa: E402
from frontend.ui_logic import parse_metrics  # noqa: E402

USERS = {u["id"]: u for u in json.loads((ROOT / "data" / "synthetic" / "users.json").read_text())}
CACHE_TTL_S = 5.0


def api_requests(api: str) -> dict[str, float]:
    text = httpx.get(f"{api}/metrics", timeout=10).text
    out: dict[str, float] = {}
    for _, labels, value in parse_metrics(text).get("unifinops_http_requests_total", []):
        key = f"{labels.get('method')} {labels.get('route')}"
        out[key] = out.get(key, 0.0) + value
    return out


def delta(before: dict[str, float], after: dict[str, float]) -> dict[str, int]:
    diff = {k: int(after.get(k, 0) - before.get(k, 0)) for k in after}
    return {k: v for k, v in sorted(diff.items()) if v > 0}


HEADINGS = {"Runs": "Workflow runs", "Knowledge": "Knowledge search"}  # others: the page name
OBSERVER = """() => { if (window.__ufo) return; window.__ufo = true; window.__lastMut = performance.now();
  new MutationObserver(() => { window.__lastMut = performance.now(); })
    .observe(document.body, {subtree: true, childList: true, characterData: true, attributes: true}); }"""
QUIET_MS = 500.0


def wait_idle(page: Page, timeout_s: float = 60) -> None:
    """Waits until Streamlit's running indicator is gone and the DOM has been quiet for QUIET_MS."""
    icon = page.locator('[data-testid="stStatusWidgetRunningIcon"]')
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        quiet = page.evaluate("() => performance.now() - window.__lastMut")
        if not icon.count() and quiet >= QUIET_MS:
            return
        time.sleep(0.05)


def visit(page: Page, api: str, name: str) -> dict[str, Any]:
    """Click -> last DOM change of the rerun (the target heading must be visible by then)."""
    before = api_requests(api)
    clicked = page.evaluate("() => performance.now()")
    page.locator('[data-testid="stSidebar"]').get_by_text(name, exact=True).click()
    page.get_by_role("heading", name=HEADINGS.get(name, name)).first.wait_for(timeout=60000)
    wait_idle(page)
    last = page.evaluate("() => window.__lastMut")
    time.sleep(0.3)  # let the last API call be counted
    return {"seconds": round(max(0.0, last - clicked) / 1000, 3),
            "api_requests": delta(before, api_requests(api))}  # fmt: skip


def act_as(page: Page, user_id: str) -> None:
    u = USERS[user_id]
    page.locator('[data-testid="stSidebar"]').get_by_role("combobox", name="Act as").first.click()
    page.get_by_role("option").filter(has_text=f"{u['name']} - {u['role']}").first.click()
    wait_idle(page)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--api", default="http://127.0.0.1:8000")
    p.add_argument("--ui-port", type=int, default=8519)
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--user", default="SYN-U-FA1", help="SYNTHETIC demo user id")
    args = p.parse_args(argv)
    httpx.get(f"{args.api}/health/ready", timeout=5).raise_for_status()
    ui = f"http://127.0.0.1:{args.ui_port}"
    proc = subprocess.Popen(  # nosec B603
        [sys.executable, "-m", "streamlit", "run", "frontend/streamlit_app.py",
         "--server.headless", "true", "--server.port", str(args.ui_port),
         "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false"],
        cwd=ROOT, env={**os.environ, "UNIFINOPS_API_URL": args.api},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    results: dict[str, Any] = {}
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                if httpx.get(f"{ui}/_stcore/health", timeout=2).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="chrome", headless=True)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            before = api_requests(args.api)
            started = time.perf_counter()
            page.goto(ui)
            page.get_by_text("SYNTHETIC DATA").first.wait_for(timeout=60000)
            page.evaluate(OBSERVER)
            wait_idle(page)
            results["initial_load"] = {
                "seconds": round(time.perf_counter() - started - QUIET_MS / 1000, 3),
                "api_requests": delta(before, api_requests(args.api)),
            }
            act_as(page, args.user)
            pages: dict[str, Any] = {}
            for name in PAGES:
                cold, warm, calls, warm_calls = [], [], [], []
                for _ in range(args.repeats):
                    time.sleep(CACHE_TTL_S + 0.5)  # cached reads expired
                    other = PAGES[0] if name != PAGES[0] else PAGES[1]
                    page.locator('[data-testid="stSidebar"]').get_by_text(other, exact=True).click()
                    wait_idle(page)
                    time.sleep(CACHE_TTL_S + 0.5)
                    c = visit(page, args.api, name)
                    cold.append(c["seconds"])
                    calls.append(c["api_requests"])
                    # Away and straight back, inside the 5 s cache TTL: the warm-cache rerun.
                    page.locator('[data-testid="stSidebar"]').get_by_text(other, exact=True).click()
                    wait_idle(page)
                    w = visit(page, args.api, name)
                    warm.append(w["seconds"])
                    warm_calls.append(w["api_requests"])
                pages[name] = {
                    "cold_s": {"median": statistics.median(cold), "max": max(cold)},
                    "warm_s": {"median": statistics.median(warm), "max": max(warm)},
                    "api_requests_cold": calls[-1],
                    "api_requests_cold_total": sum(calls[-1].values()),
                    "api_requests_warm": warm_calls[-1],
                }
                print(name, json.dumps(pages[name]), flush=True)
            results["pages"] = pages
            browser.close()
    finally:
        proc.terminate()
        proc.wait(timeout=15)
    report = {
        "synthetic": True,
        "measured_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "api": "local isolated stack",
        "user_role": USERS[args.user]["role"],
        "repeats": args.repeats,
        "method": "Playwright + system Chrome (headless). Page time = sidebar click until the last DOM "
        "change of the rerun (MutationObserver; the page heading visible, the running indicator "
        f"gone and the DOM quiet for {QUIET_MS:.0f} ms). Initial load = navigation until quiet, "
        "minus the quiet window. API requests = delta of the API's /metrics request counter "
        "(the dashboard's own /metrics reads are exempt from that counter).",
        **results,
    }
    out = ROOT / "reports" / "performance" / "ui_perf.json"
    out.write_text(json.dumps(report, indent=1) + "\n", "utf-8", newline="\n")
    print(f"written: {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

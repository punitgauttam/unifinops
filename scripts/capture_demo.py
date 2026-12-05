"""Capture dashboard screenshots and a 90-120 s demo video of UniFinOps (SYNTHETIC data, mocked LLM).

Prerequisite: PostgreSQL running (`make up`). Then: `make demo` (or
`uv run --group demo python scripts/capture_demo.py`).

What it does, locally only:
1. Reloads the SYNTHETIC dataset and policy chunks (operational tables reset; skip with --no-reset).
2. Starts the API (LLM_MODE=mock) and the Streamlit dashboard on local ports, waits for health.
3. Drives the system Chrome via Playwright (no browser download) as SYNTHETIC demo users picked in
   the sidebar. Bearer tokens never appear on screen or in the outputs.
4. Writes reports/demo_assets/: eight screenshots, demo.webm, and manifest.json with hashes and
   the on-page checks each capture passed (SYNTHETIC label present, expected content present).

Nothing here can pay, transfer, or change bank details; the approval shown is the audited human
decision endpoint, used by the SYNTHETIC finance_approver.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess  # nosec B404 - starts our own local services with fixed arguments
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from playwright.sync_api import Locator, Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "reports" / "demo_assets"
USERS = {u["id"]: u for u in json.loads((ROOT / "data" / "synthetic" / "users.json").read_text())}
EXCEPTION_PDF, CLEAN_PDF = "S04.pdf", "S01.pdf"  # labelled: needs_more_information / ready
VIDEO_MIN_S, VIDEO_MAX_S, VIDEO_TARGET_S = 90.0, 120.0, 105.0
SCREEN = {"width": 1440, "height": 900}
TALL = {"width": 1440, "height": 2600}


def label(user_id: str) -> str:
    u = USERS[user_id]
    return f"{u['name']} - {u['role']}"


def token(user_id: str) -> str:
    return str(USERS[user_id]["demo_token"])


# ---- local services ---------------------------------------------------------------------------


def _wait(url: str, what: str, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=2).status_code == 200:
                return
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{what} did not become healthy at {url}")


@contextmanager
def services(api_port: int, ui_port: int, reset: bool) -> Iterator[tuple[str, str]]:
    env = {**os.environ, "LLM_MODE": "mock", "PYTHONUNBUFFERED": "1"}
    api_url, ui_url = f"http://127.0.0.1:{api_port}", f"http://127.0.0.1:{ui_port}"
    if reset:
        for module in ("backend.db.seed", "rag.ingest"):
            subprocess.run([sys.executable, "-m", module], cwd=ROOT, env=env, check=True)  # nosec B603
    logs = Path(tempfile.mkdtemp(prefix="unifinops-demo-"))
    procs = [
        subprocess.Popen(  # nosec B603
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(api_port),
            ],
            cwd=ROOT,
            env=env,
            stdout=(logs / "api.log").open("w"),
            stderr=subprocess.STDOUT,
        ),  # fmt: skip
        subprocess.Popen(  # nosec B603
            [
                sys.executable,
                "-m",
                "streamlit",
                "run",
                "frontend/streamlit_app.py",
                "--server.headless",
                "true",
                "--server.port",
                str(ui_port),
                "--server.address",
                "127.0.0.1",
                "--browser.gatherUsageStats",
                "false",
            ],
            cwd=ROOT,
            # The demo API runs on its own port, which no Prometheus scrapes: disable the dashboard's
            # Prometheus section so the Monitoring page shows only this API's own /metrics, rather
            # than rates from some other stack.
            env={
                **env,
                "UNIFINOPS_API_URL": api_url,
                "UNIFINOPS_PROMETHEUS_URL": "",
            },  # fmt: skip
            stdout=(logs / "ui.log").open("w"),
            stderr=subprocess.STDOUT,
        ),  # fmt: skip
    ]
    try:
        _wait(f"{api_url}/health", "API")
        _wait(f"{ui_url}/_stcore/health", "dashboard")
        print(f"services healthy: API {api_url}, dashboard {ui_url} (logs in {logs})")
        yield api_url, ui_url
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=15)
            except subprocess.TimeoutExpired:
                p.kill()


# ---- dashboard driving -------------------------------------------------------------------------


class Driver:
    def __init__(self, page: Page, api_url: str) -> None:
        self.page, self.api_url = page, api_url

    def idle(self, settle: float = 0.6) -> None:
        """Wait until Streamlit has finished rerunning the script."""
        time.sleep(settle)
        status = self.page.locator('[data-testid="stStatusWidgetRunningIcon"]')
        deadline = time.monotonic() + 90
        while status.count() and time.monotonic() < deadline:
            time.sleep(0.25)
        time.sleep(0.4)

    def choose(self, name: str, option: str, scope: Locator | None = None) -> None:
        """Streamlit 1.68 selectboxes are ARIA comboboxes labelled with the widget label."""
        root = scope if scope is not None else self.page.locator("body")
        box = root.get_by_role("combobox", name=name).first
        box.scroll_into_view_if_needed()  # a box at the viewport edge opens no visible options
        box.click()
        self.page.get_by_role("option").filter(has_text=option).first.click()
        self.idle()

    def act_as(self, user_id: str) -> None:
        self.choose("Act as", label(user_id), self.page.locator('[data-testid="stSidebar"]'))

    def go(self, name: str) -> None:
        """Sidebar navigation (a radio group)."""
        self.page.locator('[data-testid="stSidebar"]').get_by_text(name, exact=True).click()
        self.idle(0.5)

    def tab(self, name: str) -> None:
        self.page.get_by_role("tab", name=name).click()
        self.idle(0.3)

    def click(self, name: str) -> None:
        self.page.get_by_role("button", name=name).first.click()
        self.idle()

    def scroll_to(self, text: str) -> None:
        self.page.get_by_text(text).first.scroll_into_view_if_needed()
        time.sleep(0.3)

    def top(self) -> None:
        self.page.get_by_text(
            "SYNTHETIC DATA - academic prototype"
        ).first.scroll_into_view_if_needed()
        time.sleep(0.3)

    def text(self) -> str:
        return str(self.page.locator("body").inner_text())

    # API lookups the script needs to pick rows on screen (tokens stay in this process).
    def latest_wf1(self) -> dict[str, Any]:
        r = httpx.get(f"{self.api_url}/runs", params={"workflow": "WF1", "limit": 1},
                      headers={"Authorization": f"Bearer {token('SYN-U-AU1')}"}, timeout=10)  # fmt: skip
        r.raise_for_status()
        rows: list[dict[str, Any]] = r.json()
        return rows[0]


def run_invoice(d: Driver, pdf: str) -> dict[str, Any]:
    d.go("Run a workflow")
    d.page.get_by_text("WF1 - Invoice to approval", exact=True).click()
    d.idle()
    d.choose("Scenario", f"{Path(pdf).stem}:")
    d.click("Submit WF1")
    # Inline: the result renders at once. Queued: the page polls the job until it finishes.
    d.page.get_by_role("button", name="Open execution details").first.wait_for(timeout=120000)
    return d.latest_wf1()


def run_fund_scan(d: Driver) -> None:
    d.go("Run a workflow")
    d.page.get_by_text("WF3 - Fund and budget monitoring", exact=True).click()
    d.idle()
    d.click("Submit WF3")
    d.page.get_by_text("Funds at risk (ranked)").first.wait_for(timeout=120000)


def open_request(d: Driver, subject_id: str) -> None:
    d.go("Approvals")
    d.tab("Work queue")
    d.choose("Open request", subject_id)


def check(page_text: str, required: list[str]) -> dict[str, bool]:
    results = {"SYNTHETIC label": "SYNTHETIC DATA" in page_text}
    results.update({f"contains {r!r}": r in page_text for r in required})
    missing = [k for k, ok in results.items() if not ok]
    if missing:
        raise AssertionError(f"capture check failed: {missing}")
    return results


# ---- captures ----------------------------------------------------------------------------------


def record_video(browser: Any, ui_url: str, api_url: str, video_dir: Path) -> dict[str, Any]:
    """One continuous take: upload two invoices, review evidence, approve, fund scan, audit."""
    context = browser.new_context(viewport=SCREEN, record_video_dir=str(video_dir),
                                  record_video_size=SCREEN)  # fmt: skip
    page = context.new_page()
    d = Driver(page, api_url)
    started = time.monotonic()

    def hold(seconds: float) -> None:
        time.sleep(seconds)

    page.goto(ui_url)
    d.idle(2)
    hold(4)  # title, SYNTHETIC banner and badge
    d.act_as("SYN-U-AP1")
    hold(2)
    exception = run_invoice(d, EXCEPTION_PDF)
    hold(5)
    clean = run_invoice(d, CLEAN_PDF)
    hold(4)
    d.act_as("SYN-U-FA1")
    open_request(d, exception["subject_id"])
    hold(3)
    for heading in ("Findings", "Policy citations", "Anomaly review signal"):
        if heading in d.text():
            d.scroll_to(heading)
            hold(4)
    d.top()
    open_request(d, clean["subject_id"])
    hold(3)
    for heading in ("Policy citations", "Anomaly review signal", "Budget"):
        if heading in d.text():
            d.scroll_to(heading)
            hold(3)
    page.get_by_label("Decision note").fill("Reviewed evidence and citations (SYNTHETIC demo).")
    hold(2)
    d.click("Approve")
    page.get_by_text("Recorded: approved").first.wait_for(timeout=30000)
    d.scroll_to("Recorded: approved")
    hold(5)
    d.top()
    d.act_as("SYN-U-FO1")
    run_fund_scan(d)
    d.scroll_to("Funds at risk (ranked)")
    hold(3)
    d.top()
    d.go("Fund risk")
    hold(6)
    d.act_as("SYN-U-AU1")
    d.go("Audit trail")
    page.get_by_label("Correlation id (shown on each workflow result)").fill(
        clean["correlation_id"]
    )
    page.keyboard.press("Enter")
    d.idle()
    hold(6)
    elapsed = time.monotonic() - started
    if elapsed < VIDEO_TARGET_S:
        d.top()
        hold(VIDEO_TARGET_S - elapsed)
    duration = time.monotonic() - started
    video = page.video
    context.close()
    if video is None:
        raise RuntimeError("Playwright did not record a video")
    target = OUT / "demo.webm"
    video.save_as(str(target))
    if not VIDEO_MIN_S <= duration <= VIDEO_MAX_S:
        raise AssertionError(f"video length {duration:.1f}s outside {VIDEO_MIN_S}-{VIDEO_MAX_S}s")
    return {"exception": exception, "clean": clean, "duration_s": round(duration, 1)}


def screenshots(browser: Any, ui_url: str, api_url: str, ids: dict[str, Any]) -> dict[str, Any]:
    context = browser.new_context(viewport=TALL)
    page = context.new_page()
    d = Driver(page, api_url)
    page.goto(ui_url)
    d.idle(2)
    shots: dict[str, Any] = {}

    def shoot(name: str, required: list[str]) -> None:
        d.top()
        shots[name] = check(d.text(), required)
        bottom = page.evaluate(
            "() => document.querySelector('[data-testid=\"stMainBlockContainer\"]')"
            ".getBoundingClientRect().bottom"
        )
        page.set_viewport_size({"width": TALL["width"], "height": max(900, int(bottom) + 40)})
        time.sleep(0.8)
        page.screenshot(path=str(OUT / name))
        page.set_viewport_size(TALL)

    # The video approved S01; the exception (S04) is still pending. S02, another labelled clean
    # invoice (high-value informational finding), is uploaded here so a pending clean case exists.
    d.act_as("SYN-U-FA1")
    open_request(d, ids["exception"]["subject_id"])
    shoot("01_invoice_exception.png", [ids["exception"]["subject_id"], "price_mismatch",
                                       "Needs more information", "Policy citations"])  # fmt: skip
    d.act_as("SYN-U-AP1")
    clean_again = run_invoice(d, "S02.pdf")
    d.act_as("SYN-U-FA1")
    open_request(d, clean_again["subject_id"])
    shoot("02_invoice_clean.png", [clean_again["subject_id"], "Ready for human review",
                                   "Policy citations"])  # fmt: skip
    d.act_as("SYN-U-FO1")
    d.go("Fund risk")
    shoot("03_fund_risk_monitoring.png", ["SYN-F-05", "SYN-F-03", "SYN-F-10", "SYN-F-07",
                                          "ranked by projected overrun", "Brief for SYN-U-FO1"])  # fmt: skip
    d.act_as("SYN-U-AU1")
    d.go("Audit trail")
    page.get_by_label("Correlation id (shown on each workflow result)").fill(
        ids["clean"]["correlation_id"]
    )
    page.keyboard.press("Enter")
    d.idle()
    shoot("04_audit_trail.png", ["SYN-U-FA1", "human_decision", "workflow_started", "1 human decision",
                                 "approval_requested"])  # fmt: skip
    d.go("Overview")
    shoot("05_overview.png", ["Workflow runs", "Pending approvals", "Recent workflow runs",
                              "API ready"])  # fmt: skip
    d.go("Runs")
    d.choose("Run", ids["exception"]["subject_id"])
    shoot("06_run_details.png", ["Execution mode", "Latency breakdown by agent",
                                 "Execution timeline", "Factual events only"])  # fmt: skip
    # (the timeline rows are drawn on a canvas data grid, so they are not in the page text)
    d.go("Knowledge")
    page.get_by_label("Query").fill("competitive bidding threshold")
    d.click("Search")
    shoot("07_knowledge_search.png", ["chunk(s) in", "Retrieval only"])
    d.go("Monitoring")
    shoot("08_monitoring.png", ["HTTP requests", "Stage latency", "API p95"])
    context.close()
    return {"checks": shots, "clean_for_screenshot": clean_again}


# ---- verification ------------------------------------------------------------------------------


def decoded_duration(browser: Any, video: Path) -> float:
    """Play the saved file in the browser and read its real duration (seek to the end first:
    recorder WebM files may lack a duration header)."""
    page = browser.new_page()
    page.goto(video.resolve().as_uri())
    page.wait_for_function("() => document.querySelector('video')?.readyState >= 1", timeout=30000)
    page.evaluate(
        "() => { const v = document.querySelector('video'); v.pause(); v.currentTime = 1e6; }"
    )
    page.wait_for_function("() => Number.isFinite(document.querySelector('video').duration)",
                           timeout=30000)  # fmt: skip
    duration = float(page.evaluate("() => document.querySelector('video').duration"))
    page.close()
    return round(duration, 2)


def _png_stats(path: Path) -> dict[str, Any]:
    import zlib

    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path.name} is not a PNG")
    width, height = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    # Decompress IDAT and count distinct byte values as a cheap "not blank" signal.
    idat = b"".join(data[i + 8 : i + 8 + int.from_bytes(data[i : i + 4], "big")]
                    for i in _chunks(data, b"IDAT"))  # fmt: skip
    raw = zlib.decompress(idat)
    distinct = len(set(raw[:: max(1, len(raw) // 200000)]))
    if distinct < 40 or len(data) < 50_000:
        raise AssertionError(f"{path.name} looks blank ({distinct} distinct values, {len(data)} B)")
    return {"bytes": len(data), "width": width, "height": height, "distinct_byte_values": distinct}


def _chunks(data: bytes, kind: bytes) -> list[int]:
    out, i = [], 8
    while i < len(data):
        length = int.from_bytes(data[i : i + 4], "big")
        if data[i + 4 : i + 8] == kind:
            out.append(i)
        i += 12 + length
    return out


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--no-reset", action="store_true", help="keep current database contents")
    parser.add_argument("--api-port", type=int, default=8765)
    parser.add_argument("--ui-port", type=int, default=8766)
    parser.add_argument("--channel", default="chrome", help="installed browser channel to drive")
    args = parser.parse_args(argv)
    OUT.mkdir(parents=True, exist_ok=True)
    with services(args.api_port, args.ui_port, not args.no_reset) as (api_url, ui_url):
        with sync_playwright() as p, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            browser = p.chromium.launch(channel=args.channel)
            take = record_video(browser, ui_url, api_url, Path(tmp))
            shots = screenshots(browser, ui_url, api_url, take)
            take["decoded_duration_s"] = decoded_duration(browser, OUT / "demo.webm")
            browser.close()
            shutil.rmtree(tmp, ignore_errors=True)
    if not VIDEO_MIN_S <= take["decoded_duration_s"] <= VIDEO_MAX_S:
        raise AssertionError(f"decoded video length {take['decoded_duration_s']}s out of range")
    video = OUT / "demo.webm"
    head = video.read_bytes()[:4]
    if head != b"\x1a\x45\xdf\xa3" or video.stat().st_size < 200_000:
        raise AssertionError("demo.webm is missing, not WebM, or implausibly small")
    files = {name: {**_png_stats(OUT / name), "sha256": _sha256(OUT / name),
                    "page_checks": checks}
             for name, checks in shots["checks"].items()}  # fmt: skip
    files["demo.webm"] = {"bytes": video.stat().st_size, "sha256": _sha256(video),
                          "duration_s_wall_clock": take["duration_s"],
                          "duration_s_decoded": take["decoded_duration_s"],
                          "content": "upload S04 (exception) and S01 (clean) as ap_officer; review "
                                     "findings, citations, budget and anomaly signal; approve S01 "
                                     "as finance_approver; WF3 fund scan as fund_owner; audit "
                                     "trail as auditor"}  # fmt: skip
    manifest = {
        "synthetic": True,
        "notice": "SYNTHETIC data, mocked LLM, academic prototype; not a UC system.",
        "captured_on": dt.date.today().isoformat(),
        "browser_channel": args.channel,
        "scenarios": {"exception": "S04", "clean_video": "S01", "clean_screenshot": "S02"},
        "files": files,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", "utf-8", newline="\n")
    print(json.dumps({k: {kk: v[kk] for kk in v if kk != "page_checks"} for k, v in files.items()},
                     indent=2))  # fmt: skip
    print("DEMO CAPTURE: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

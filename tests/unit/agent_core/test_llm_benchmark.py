"""The opt-in real-provider benchmark measures TTFT, latency, tokens and failure categories from a
streaming provider (here a fake one; CI never calls a real provider)."""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

SPEC = importlib.util.spec_from_file_location(
    "llm_benchmark", Path(__file__).resolve().parents[3] / "scripts" / "llm_benchmark.py"
)
assert SPEC and SPEC.loader
bench = importlib.util.module_from_spec(SPEC)
sys.modules["llm_benchmark"] = bench
SPEC.loader.exec_module(bench)


class Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        self.t += 0.1
        return self.t


def fake_stream(**_: Any) -> Iterator[dict[str, Any]]:
    yield {"choices": [{"delta": {"content": ""}}]}
    yield {"choices": [{"delta": {"content": "Three-way "}}]}
    yield {"choices": [{"delta": {"content": "match."}}]}
    yield {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 20, "completion_tokens": 4}}


class RateLimitError(Exception):
    pass


def test_streaming_request_records_ttft_latency_and_tokens() -> None:
    row = bench.one_request(fake_stream, "ollama/x", "p", timeout_s=5, max_tokens=8, retries=0,
                            clock=Clock())  # fmt: skip
    assert row["ok"] and row["ttft_s"] == pytest.approx(0.1) and row["total_s"] > row["ttft_s"]
    assert row["first_visible_token_s"] == pytest.approx(0.1)
    assert row["usage"] == {"prompt_tokens": 20, "completion_tokens": 4}
    summary = bench.summarize("ollama/x", [row, row], 0.0)
    assert summary["tokens"] == {"prompt": 40, "completion": 8, "reported_by_provider_for": 2}
    assert summary["failed"] == 0 and summary["cost_usd"] == 0.0


def test_reasoning_tokens_count_for_ttft_but_not_for_visible_output() -> None:
    def thinking(**_: Any) -> Iterator[dict[str, Any]]:
        yield {"choices": [{"delta": {"reasoning_content": "hmm"}}]}
        yield {"choices": [{"delta": {"reasoning_content": "more"}}]}
        yield {"choices": [{"delta": {"content": "Answer"}}]}

    row = bench.one_request(thinking, "ollama/r", "p", timeout_s=5, max_tokens=8, retries=0,
                            clock=Clock())  # fmt: skip
    assert row["ttft_s"] == pytest.approx(0.1)
    assert row["first_visible_token_s"] == pytest.approx(0.3)


def test_rate_limits_are_counted_and_retried_then_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bench.time, "sleep", lambda _: None)

    def limited(**_: Any) -> Iterator[dict[str, Any]]:
        raise RateLimitError("429 with prompt text that must not be stored")

    row = bench.one_request(limited, "openai/x", "p", timeout_s=5, max_tokens=8, retries=2)
    assert not row["ok"] and row["rate_limited"] == 3 and row["retries"] == 2
    assert row["error_type"] == "RateLimitError" and "prompt" not in str(row)
    assert bench.summarize("openai/x", [row], None)["cost_usd"].startswith("unavailable")


def test_hosted_provider_needs_explicit_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_BENCH_MODEL", "openai/some-model")
    assert bench.main(["--requests", "1"]) == 2
    monkeypatch.delenv("LLM_BENCH_MODEL")
    assert bench.main([]) == 2

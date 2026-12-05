"""Provider guard: bounded concurrency, bounded retries for retryable errors only, circuit
breaker, and fail-closed workflow outcomes. No live provider is called."""

from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any

import pytest

from agents.llm import (
    CircuitBreaker,
    LLMResponse,
    Message,
    ProviderLimits,
    ProviderUnavailable,
    ResilientLLM,
    ScriptedLLM,
    SimulatedLatencyLLM,
    error_category,
)


class RateLimitError(Exception):
    pass


class BadRequestError(Exception):
    pass


class Flaky:
    model_name = "fake-model"

    def __init__(self, errors: list[Exception]) -> None:
        self.errors, self.calls = errors, 0

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return LLMResponse(content="{}")


def guard(inner: Any, limits: ProviderLimits, breaker: CircuitBreaker | None = None,
          sem: threading.BoundedSemaphore | None = None) -> tuple[ResilientLLM, list[float]]:  # fmt: skip
    sleeps: list[float] = []
    return ResilientLLM(inner, limits, sem or threading.BoundedSemaphore(limits.max_concurrency),
                        breaker or CircuitBreaker(3, 30), sleep=sleeps.append, rng=lambda: 1.0), sleeps  # fmt: skip


def test_retryable_errors_are_retried_with_bounded_exponential_backoff() -> None:
    inner = Flaky([RateLimitError(), TimeoutError()])
    llm, sleeps = guard(inner, ProviderLimits(max_retries=2, backoff_base_s=1, backoff_max_s=8))
    assert llm.complete([], []).content == "{}"
    assert inner.calls == 3 and sleeps == [1.0, 2.0]


def test_retries_are_bounded_then_the_error_surfaces() -> None:
    inner = Flaky([RateLimitError(), RateLimitError(), RateLimitError()])
    llm, sleeps = guard(inner, ProviderLimits(max_retries=1))
    with pytest.raises(RateLimitError):
        llm.complete([], [])
    assert inner.calls == 2 and len(sleeps) == 1  # no retry storm


def test_non_retryable_errors_are_not_retried() -> None:
    inner = Flaky([BadRequestError()])
    llm, sleeps = guard(inner, ProviderLimits(max_retries=3))
    with pytest.raises(BadRequestError):
        llm.complete([], [])
    assert inner.calls == 1 and sleeps == []


def test_backoff_never_exceeds_the_cap() -> None:
    llm, _ = guard(Flaky([]), ProviderLimits(backoff_base_s=1, backoff_max_s=8))
    assert max(llm._backoff(a) for a in range(10)) == 8.0


def test_circuit_opens_after_consecutive_failures_and_half_opens_once() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failures=2, reset_after_s=10, clock=lambda: now[0])
    inner = Flaky([BadRequestError(), BadRequestError()])
    llm, _ = guard(inner, ProviderLimits(max_retries=0), breaker=breaker)
    for _ in range(2):
        with pytest.raises(BadRequestError):
            llm.complete([], [])
    assert breaker.state == "open"
    with pytest.raises(ProviderUnavailable):
        llm.complete([], [])
    assert inner.calls == 2  # the open circuit did not reach the provider
    now[0] = 11.0
    assert breaker.state == "half_open"
    assert llm.complete([], []).content == "{}"  # the single trial call succeeds
    assert breaker.state == "closed"


def test_failed_trial_call_reopens_the_circuit() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failures=1, reset_after_s=5, clock=lambda: now[0])
    breaker.record_failure()
    now[0] = 6.0
    assert breaker.allow() and not breaker.allow()  # exactly one trial
    breaker.record_failure()
    assert breaker.state == "open"


def test_concurrency_cap_refuses_instead_of_queueing_forever() -> None:
    sem = threading.BoundedSemaphore(1)
    sem.acquire()  # the only slot is taken
    llm, _ = guard(Flaky([]), ProviderLimits(max_concurrency=1, acquire_timeout_s=0.05), sem=sem)
    with pytest.raises(ProviderUnavailable):
        llm.complete([], [])


def test_slot_is_released_after_errors() -> None:
    sem = threading.BoundedSemaphore(1)
    llm, _ = guard(
        Flaky([BadRequestError()]), ProviderLimits(max_concurrency=1, max_retries=0), sem=sem
    )
    with pytest.raises(BadRequestError):
        llm.complete([], [])
    assert sem.acquire(timeout=0.01)


def test_error_categories() -> None:
    assert error_category(RateLimitError()) == "rate_limited"
    assert error_category(TimeoutError()) == "timeout"
    assert error_category(ProviderUnavailable()) == "unavailable"
    assert error_category(BadRequestError()) == "error"


def test_limits_from_env_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "0")
    with pytest.raises(ValueError):
        ProviderLimits.from_env()
    monkeypatch.setenv("LLM_MAX_CONCURRENCY", "8")
    monkeypatch.setenv("LLM_MAX_RETRIES", "9")
    with pytest.raises(ValueError):
        ProviderLimits.from_env()


def test_simulated_latency_wraps_the_mock_and_keeps_its_name() -> None:
    llm = SimulatedLatencyLLM(ScriptedLLM(responses=[LLMResponse(content="x")]), 0.001)
    assert llm.model_name == "mock-llm-v1" and llm.complete([], []).content == "x"

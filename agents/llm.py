"""LLM client protocol, a LiteLLM provider adapter, and a scripted mock for tests and offline demo.

LiteLLM is used only as a transport to a provider. The tool loop lives in agents/base.py.
"""

from __future__ import annotations

import json
import os
import random
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, Field

from backend.observability import LLM_EVENTS, LLM_INFLIGHT, LLM_LATENCY, LLM_TOKENS, label

Message = dict[str, Any]


class ToolCall(BaseModel):
    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class LLMResponse(BaseModel):
    content: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)


class LLMClient(Protocol):
    @property
    def model_name(self) -> str: ...

    def complete(
        self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]
    ) -> LLMResponse: ...


class LiteLLMClient:
    """Live provider adapter. Configured only by environment variables; never used in CI."""

    def __init__(
        self,
        model: str | None = None,
        completion: Callable[..., Any] | None = None,
        timeout_s: float | None = None,
    ) -> None:
        self._model = model or os.environ.get("LLM_MODEL", "")
        if not self._model:
            raise RuntimeError("LLM_MODEL is not set; use the mocked LLM or configure a provider")
        self._timeout = timeout_s or float(os.environ.get("LLM_TIMEOUT_SECONDS", "45"))
        if completion is None:
            import litellm

            completion = litellm.completion
        self._completion = completion

    @property
    def model_name(self) -> str:
        return self._model

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": list(messages),
            "temperature": float(os.environ.get("LLM_TEMPERATURE", "0")),
            "timeout": self._timeout,
        }
        if tools:
            kwargs["tools"] = list(tools)
        if os.environ.get("LLM_API_BASE"):
            kwargs["api_base"] = os.environ["LLM_API_BASE"]
        raw = self._completion(**kwargs)
        usage = raw.get("usage") if hasattr(raw, "get") else None
        if usage:
            for kind in ("prompt_tokens", "completion_tokens"):
                count = usage.get(kind) if hasattr(usage, "get") else None
                if isinstance(count, int) and count >= 0:
                    LLM_TOKENS.labels(label(self._model), kind).inc(count)
        message = raw["choices"][0]["message"]
        calls = []
        for tc in message.get("tool_calls") or []:
            fn = tc["function"]
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"__unparseable__": fn.get("arguments")}
            calls.append(
                ToolCall(
                    id=tc["id"], name=fn["name"], arguments=args if isinstance(args, dict) else {}
                )
            )
        return LLMResponse(content=message.get("content"), tool_calls=calls)


Policy = Callable[[Sequence[Message], Sequence[dict[str, Any]]], LLMResponse]


class ScriptedLLM:
    """Deterministic stand-in for an LLM. Either replays a fixed list of responses or delegates to
    a policy function that inspects the conversation. Records every request it receives."""

    def __init__(
        self,
        responses: Sequence[LLMResponse] | None = None,
        policy: Policy | None = None,
        model: str = "mock-llm-v1",
    ) -> None:
        if (responses is None) == (policy is None):
            raise ValueError("give exactly one of responses or policy")
        self._responses = list(responses or [])
        self._policy = policy
        self._model = model
        self.requests: list[tuple[list[Message], list[dict[str, Any]]]] = []

    @property
    def model_name(self) -> str:
        return self._model

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        self.requests.append((list(messages), list(tools)))
        if self._policy is not None:
            return self._policy(messages, tools)
        if not self._responses:
            return LLMResponse(content="")
        return self._responses.pop(0)


# ---- provider protection: concurrency cap, bounded retries, circuit breaker --------------------

# Error types worth one more try (by class name, so no provider SDK import is needed). Anything
# else (bad request, auth, content policy, schema problems) is not retried.
RETRYABLE = frozenset({
    "Timeout", "TimeoutError", "APITimeoutError", "RateLimitError", "ServiceUnavailableError",
    "APIConnectionError", "InternalServerError", "ConnectionError", "ReadTimeout",
})  # fmt: skip


class ProviderUnavailable(RuntimeError):
    """Raised instead of calling the provider (circuit open or no concurrency slot in time).
    The agent loop turns it into status llm_error, and the workflow fails closed."""


def error_category(exc: BaseException) -> str:
    name = type(exc).__name__
    if "RateLimit" in name:
        return "rate_limited"
    if "Timeout" in name:
        return "timeout"
    if isinstance(exc, ProviderUnavailable):
        return "unavailable"
    return "retryable" if name in RETRYABLE else "error"


class CircuitBreaker:
    """Opens after `failures` consecutive failed calls; after `reset_after_s` one trial call is
    let through (half-open). Success closes it; failure re-opens it. Thread-safe."""

    def __init__(
        self,
        failures: int = 5,
        reset_after_s: float = 30.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.failures, self.reset_after_s, self._clock = failures, reset_after_s, clock
        self._count = 0
        self._opened_at: float | None = None
        self._trial = False
        self._lock = threading.Lock()

    @property
    def state(self) -> str:
        with self._lock:
            if self._opened_at is None:
                return "closed"
            return "half_open" if self._clock() - self._opened_at >= self.reset_after_s else "open"

    def allow(self) -> bool:
        with self._lock:
            if self._opened_at is None:
                return True
            if self._clock() - self._opened_at >= self.reset_after_s and not self._trial:
                self._trial = True  # exactly one trial call while half-open
                return True
            return False

    def record_success(self) -> None:
        with self._lock:
            self._count, self._opened_at, self._trial = 0, None, False

    def record_failure(self) -> None:
        with self._lock:
            self._count += 1
            if self._trial or self._count >= self.failures:
                self._opened_at, self._trial = self._clock(), False


@dataclass(frozen=True)
class ProviderLimits:
    max_concurrency: int = 4  # per process; fleet cap = processes x this (see scaling docs)
    acquire_timeout_s: float = 30.0
    max_retries: int = 1
    backoff_base_s: float = 1.0
    backoff_max_s: float = 8.0
    circuit_failures: int = 5
    circuit_reset_s: float = 30.0

    @classmethod
    def from_env(cls) -> ProviderLimits:
        env = os.environ.get
        limits = cls(
            max_concurrency=int(env("LLM_MAX_CONCURRENCY", "4")),
            acquire_timeout_s=float(env("LLM_ACQUIRE_TIMEOUT_S", "30")),
            max_retries=int(env("LLM_MAX_RETRIES", "1")),
            backoff_base_s=float(env("LLM_BACKOFF_BASE_S", "1")),
            backoff_max_s=float(env("LLM_BACKOFF_MAX_S", "8")),
            circuit_failures=int(env("LLM_CIRCUIT_FAILURES", "5")),
            circuit_reset_s=float(env("LLM_CIRCUIT_RESET_S", "30")),
        )
        if not (1 <= limits.max_concurrency <= 256 and 0 <= limits.max_retries <= 3):
            raise ValueError("LLM_MAX_CONCURRENCY must be 1-256 and LLM_MAX_RETRIES 0-3")
        if limits.acquire_timeout_s <= 0 or limits.circuit_failures < 1:
            raise ValueError("LLM_ACQUIRE_TIMEOUT_S must be > 0 and LLM_CIRCUIT_FAILURES >= 1")
        return limits


class ResilientLLM:
    """Wraps a client with a shared per-model concurrency cap, bounded retries with exponential
    backoff and full jitter (retryable errors only), and a circuit breaker. It never makes an
    outcome more permissive: every refusal or final failure raises, and the agent loop records
    llm_error, which the orchestrator turns into a needs-information finding."""

    def __init__(
        self,
        inner: LLMClient,
        limits: ProviderLimits,
        semaphore: threading.BoundedSemaphore,
        breaker: CircuitBreaker,
        sleep: Callable[[float], None] = time.sleep,
        rng: Callable[[], float] = random.random,
    ) -> None:
        self._inner, self._limits = inner, limits
        self._sem, self._breaker, self._sleep, self._rng = semaphore, breaker, sleep, rng
        self.attempts = 0

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    def _backoff(self, attempt: int) -> float:
        cap = min(self._limits.backoff_max_s, self._limits.backoff_base_s * 2.0**attempt)
        return float(cap * self._rng())

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        model = label(self.model_name)
        if not self._breaker.allow():
            LLM_EVENTS.labels(model, "circuit_open").inc()
            raise ProviderUnavailable("model provider circuit is open")
        if not self._sem.acquire(timeout=self._limits.acquire_timeout_s):
            LLM_EVENTS.labels(model, "concurrency_refused").inc()
            raise ProviderUnavailable("no model concurrency slot within the deadline")
        try:
            for attempt in range(self._limits.max_retries + 1):
                self.attempts += 1
                started = time.perf_counter()
                LLM_INFLIGHT.labels(model).inc()
                try:
                    response = self._inner.complete(messages, tools)
                except Exception as exc:
                    category = error_category(exc)
                    LLM_LATENCY.labels(model, category).observe(time.perf_counter() - started)
                    LLM_EVENTS.labels(model, category).inc()
                    if (
                        category in ("rate_limited", "timeout", "retryable")
                        and attempt < self._limits.max_retries
                    ):
                        LLM_EVENTS.labels(model, "retry").inc()
                        self._sleep(self._backoff(attempt))
                        continue
                    self._breaker.record_failure()
                    raise
                finally:
                    LLM_INFLIGHT.labels(model).dec()
                LLM_LATENCY.labels(model, "ok").observe(time.perf_counter() - started)
                self._breaker.record_success()
                return response
            raise AssertionError("unreachable")  # pragma: no cover
        finally:
            self._sem.release()


class SimulatedLatencyLLM:
    """Adds a fixed delay to a mocked model (LLM_MOCK_LATENCY_MS) so capacity tests can show how
    a slow provider affects the system. A SIMULATED delay: it is not a measurement of any model."""

    def __init__(self, inner: LLMClient, delay_s: float) -> None:
        self._inner, self._delay = inner, delay_s

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    def complete(self, messages: Sequence[Message], tools: Sequence[dict[str, Any]]) -> LLMResponse:
        time.sleep(self._delay)
        return self._inner.complete(messages, tools)


_guards: dict[str, tuple[threading.BoundedSemaphore, CircuitBreaker]] = {}
_guards_lock = threading.Lock()


def protected(inner: LLMClient, limits: ProviderLimits | None = None) -> ResilientLLM:
    """The process-wide guard for this model: every agent in this process shares one semaphore
    and one circuit breaker per model."""
    limits = limits or ProviderLimits.from_env()
    with _guards_lock:
        if inner.model_name not in _guards:
            _guards[inner.model_name] = (
                threading.BoundedSemaphore(limits.max_concurrency),
                CircuitBreaker(limits.circuit_failures, limits.circuit_reset_s),
            )
        sem, breaker = _guards[inner.model_name]
    return ResilientLLM(inner, limits, sem, breaker)

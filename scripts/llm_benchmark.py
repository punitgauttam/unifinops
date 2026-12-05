"""Opt-in real-provider LLM benchmark (never run in CI; CI uses the mocked LLM).

Measures, per request: time to first token (streaming), total latency, prompt and completion
tokens, retries, timeouts and rate-limit responses, and a cost estimate when LiteLLM knows the
model's price (otherwise "unavailable"). Prompts are short SYNTHETIC finance texts; no real data.

Usage (configure the provider through environment variables; the key is never printed):
    LLM_BENCH_MODEL=ollama/llama3.1:8b LLM_API_BASE=http://127.0.0.1:11434 \
        uv run python scripts/llm_benchmark.py --requests 5
    # hosted providers can cost money: they also need --confirm-paid
    LLM_BENCH_MODEL=openai/<model> LLM_API_KEY=... uv run python scripts/llm_benchmark.py --confirm-paid

Writes reports/performance/llm_benchmark_<model>_<timestamp>.json.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import statistics
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from agents.llm import error_category  # noqa: E402

LOCAL_PREFIXES = ("ollama/", "ollama_chat/", "lm_studio/", "hosted_vllm/")
PROMPTS = [
    "SYNTHETIC example. In two sentences, explain why an invoice that bills 11% above its "
    "purchase order price should go to a human reviewer.",
    "SYNTHETIC example. List three documents an accounts-payable officer checks before an "
    "invoice is ready for approval. Answer in one line.",
    "SYNTHETIC example. A fund has spent 82% of its budget with 40% of the year elapsed. "
    "Write one sentence for the fund owner.",
    "SYNTHETIC example. What is a three-way match? One sentence.",
    "SYNTHETIC example. Name one risk of splitting a purchase into smaller orders. One sentence.",
]


def _usage(chunk: Any) -> dict[str, int] | None:
    usage = chunk.get("usage") if hasattr(chunk, "get") else getattr(chunk, "usage", None)
    if not usage:
        return None
    get = usage.get if hasattr(usage, "get") else lambda k: getattr(usage, k, None)
    p, c = get("prompt_tokens"), get("completion_tokens")
    if isinstance(p, int) and isinstance(c, int):
        return {"prompt_tokens": p, "completion_tokens": c}
    return None


def _delta(chunk: Any, field: str) -> str:
    try:
        delta = chunk["choices"][0]["delta"]
        value = delta.get(field) if hasattr(delta, "get") else getattr(delta, field, None)
    except (KeyError, IndexError, TypeError):
        return ""
    return value or ""


def _delta_text(chunk: Any) -> str:
    return _delta(chunk, "content")


def one_request(
    completion: Callable[..., Iterable[Any]],
    model: str,
    prompt: str,
    *,
    timeout_s: float,
    max_tokens: int,
    retries: int,
    clock: Callable[[], float] = time.perf_counter,
) -> dict[str, Any]:
    events = {"retries": 0, "timeouts": 0, "rate_limited": 0}
    for attempt in range(retries + 1):
        started = clock()
        first: float | None = None  # first streamed token of any kind (answer or reasoning)
        first_visible: float | None = None  # first token of the visible answer
        text, usage = [], None
        try:
            kwargs: dict[str, Any] = {"model": model, "stream": True, "timeout": timeout_s,
                                      "max_tokens": max_tokens, "temperature": 0,
                                      "stream_options": {"include_usage": True},
                                      "messages": [{"role": "user", "content": prompt}]}  # fmt: skip
            if os.environ.get("LLM_API_BASE"):
                kwargs["api_base"] = os.environ["LLM_API_BASE"]
            for chunk in completion(**kwargs):
                piece = _delta_text(chunk)
                reasoning = _delta(chunk, "reasoning_content")
                if piece or reasoning:
                    now = clock()
                    first = now if first is None else first
                    if piece and first_visible is None:
                        first_visible = now
                text.append(piece)
                usage = _usage(chunk) or usage
            total = clock() - started
            return {"ok": True, "attempts": attempt + 1, "ttft_s": None if first is None else
                    round(first - started, 4),
                    "first_visible_token_s": None if first_visible is None else
                    round(first_visible - started, 4), "total_s": round(total, 4),
                    "output_chars": len("".join(text)), "usage": usage,
                    "tokens_source": "provider" if usage else "unavailable", **events}  # fmt: skip
        except Exception as exc:  # noqa: BLE001 - recorded by category, never the message
            category = error_category(exc)
            if category == "timeout":
                events["timeouts"] += 1
            if category == "rate_limited":
                events["rate_limited"] += 1
            if attempt < retries and category in ("timeout", "rate_limited", "retryable"):
                events["retries"] += 1
                time.sleep(min(8.0, 2.0**attempt))
                continue
            return {"ok": False, "attempts": attempt + 1, "error_type": type(exc).__name__,
                    "category": category, "total_s": round(clock() - started, 4), **events}  # fmt: skip
    raise AssertionError("unreachable")


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))], 4)


def summarize(model: str, rows: list[dict[str, Any]], cost: float | None) -> dict[str, Any]:
    ok = [r for r in rows if r["ok"]]
    totals = [r["total_s"] for r in ok]
    ttft = [r["ttft_s"] for r in ok if r.get("ttft_s") is not None]
    prompt = sum(r["usage"]["prompt_tokens"] for r in ok if r.get("usage"))
    completion = sum(r["usage"]["completion_tokens"] for r in ok if r.get("usage"))
    return {
        "model": model, "requests": len(rows), "succeeded": len(ok),
        "failed": len(rows) - len(ok),
        "ttft_s": {"p50": _pct(ttft, 0.5), "p95": _pct(ttft, 0.95), "max": max(ttft, default=None)},
        "total_s": {"mean": round(statistics.fmean(totals), 4) if totals else None,
                    "p50": _pct(totals, 0.5), "p95": _pct(totals, 0.95),
                    "max": max(totals, default=None)},
        "tokens": {"prompt": prompt, "completion": completion,
                   "reported_by_provider_for": sum(1 for r in ok if r.get("usage"))},
        "completion_tokens_per_s": round(completion / sum(totals), 2) if totals and completion else None,
        "retries": sum(r["retries"] for r in rows), "timeouts": sum(r["timeouts"] for r in rows),
        "rate_limited": sum(r["rate_limited"] for r in rows),
        "cost_usd": cost if cost is not None else "unavailable (no LiteLLM price for this model)",
    }  # fmt: skip


def estimate_cost(model: str, prompt: int, completion: int) -> float | None:
    if model.startswith(LOCAL_PREFIXES):
        return 0.0  # local inference: no provider charge (hardware and energy not counted)
    try:
        import litellm

        prompt_cost, completion_cost = litellm.cost_per_token(
            model=model, prompt_tokens=prompt, completion_tokens=completion
        )
        return round(float(prompt_cost) + float(completion_cost), 6)
    except Exception:  # noqa: BLE001 - unknown model price
        return None


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--requests", type=int, default=5)
    p.add_argument("--timeout-s", type=float, default=90.0)
    p.add_argument("--max-tokens", type=int, default=120)
    p.add_argument("--retries", type=int, default=1)
    p.add_argument("--confirm-paid", action="store_true",
                   help="required for hosted (possibly paid) providers")  # fmt: skip
    args = p.parse_args(argv)
    model = os.environ.get("LLM_BENCH_MODEL", "")
    if not model:
        print(
            "LLM_BENCH_MODEL is not set: nothing to benchmark (real-provider validation pending)."
        )
        return 2
    if not model.startswith(LOCAL_PREFIXES) and not args.confirm_paid:
        print(f"{model} looks like a hosted provider that may charge per token; rerun with "
              "--confirm-paid if that is intended.")  # fmt: skip
        return 2
    import litellm

    rows = [one_request(litellm.completion, model, PROMPTS[i % len(PROMPTS)],
                        timeout_s=args.timeout_s, max_tokens=args.max_tokens,
                        retries=args.retries) for i in range(args.requests)]  # fmt: skip
    ok = [r for r in rows if r["ok"] and r.get("usage")]
    cost = estimate_cost(model, sum(r["usage"]["prompt_tokens"] for r in ok),
                         sum(r["usage"]["completion_tokens"] for r in ok))  # fmt: skip
    summary = summarize(model, rows, cost)
    report: dict[str, Any] = {
        "synthetic_prompts": True, "measured_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "api_base": "set" if os.environ.get("LLM_API_BASE") else "provider default",
        "settings": {"requests": args.requests, "max_tokens": args.max_tokens,
                     "timeout_s": args.timeout_s, "retries": args.retries, "temperature": 0},
        "summary": summary, "requests": rows,
    }  # fmt: skip
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", model)
    out = (
        ROOT
        / "reports"
        / "performance"
        / f"llm_benchmark_{slug}_{dt.datetime.now():%Y%m%d_%H%M%S}.json"
    )
    out.write_text(json.dumps(report, indent=1) + "\n", "utf-8", newline="\n")
    print(json.dumps(summary, indent=1))
    print(f"written: {out.relative_to(ROOT)}")
    return 0 if summary["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

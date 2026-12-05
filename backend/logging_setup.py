"""Structured JSON logging with a correlation ID. Never log secrets or invoice contents.

The correlation ID is, in order of precedence: the workflow run's `correlation_id` while a run
executes (the same value as its audit events), `job:<id>` while a worker handles a job, and the
HTTP request ID (`X-Request-ID`, echoed in the response) for the rest of a request."""

from __future__ import annotations

import contextvars
import datetime as dt
import json
import logging
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar("correlation_id", default="-")
_SAFE_ID = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def safe_request_id(value: str | None) -> str:
    """A caller-supplied request ID if it is short and plain, otherwise a fresh one (log safety)."""
    if value and _SAFE_ID.match(value):
        return value
    return uuid.uuid4().hex


@contextmanager
def correlation(value: str) -> Iterator[None]:
    token = correlation_id.set(value)
    try:
        yield
    finally:
        correlation_id.reset(token)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "correlation_id": correlation_id.get(),
        }
        if record.exc_info and record.exc_info[0] is not None:
            # Type only: exception messages can contain document text or SQL parameters.
            entry["error_type"] = record.exc_info[0].__name__
        return json.dumps(entry)


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)

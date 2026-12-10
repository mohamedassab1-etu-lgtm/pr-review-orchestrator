"""Structured JSONL execution tracing and `traced()` node wrapper."""

from __future__ import annotations

import contextvars
import functools
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from prreview.schemas import AgentName, AgentReport

logger = logging.getLogger(__name__)

MAX_TRACE_ERROR_CHARS = 500

_current_trace_logger: contextvars.ContextVar[TraceLogger | None] = contextvars.ContextVar(
    "prreview_trace_logger",
    default=None,
)


class TraceRecord(BaseModel):
    """Single JSONL trace entry for one graph node execution."""

    ts: str
    run_id: str
    node: str
    status: str
    seconds: float
    tokens_in: int = 0
    tokens_out: int = 0
    error: str | None = None


class TraceLogger:
    """Appends one sanitized JSONL line per node execution to `TRACE_DIR`."""

    def __init__(self, trace_dir: Path, run_id: str) -> None:
        self.trace_dir = Path(trace_dir)
        self.run_id = run_id
        self.path = self.trace_dir / f"{run_id}.jsonl"

    def write(
        self,
        *,
        node: str,
        status: str,
        seconds: float,
        tokens_in: int = 0,
        tokens_out: int = 0,
        error: str | None = None,
    ) -> TraceRecord:
        """Write one JSONL trace record, truncating any error text to 500 chars."""
        safe_error = error[:MAX_TRACE_ERROR_CHARS] if error is not None else None
        record = TraceRecord(
            ts=datetime.now(tz=UTC).isoformat(),
            run_id=self.run_id,
            node=node,
            status=status,
            seconds=round(seconds, 6),
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            error=safe_error,
        )
        self.trace_dir.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(record.model_dump_json() + "\n")
        return record


def set_current_trace_logger(trace_logger: TraceLogger | None) -> contextvars.Token[TraceLogger | None]:
    """Bind a `TraceLogger` for the active run context."""
    return _current_trace_logger.set(trace_logger)


def reset_current_trace_logger(token: contextvars.Token[TraceLogger | None]) -> None:
    """Restore the previous `TraceLogger` context."""
    _current_trace_logger.reset(token)


def _extract_metrics(result: Any, agent: AgentName | None) -> tuple[str, int, int, str | None]:
    if not isinstance(result, dict):
        return "ok", 0, 0, None

    reports = result.get("reports")
    if not isinstance(reports, list) or not reports:
        trace_error = result.get("trace_error")
        err = str(trace_error)[:MAX_TRACE_ERROR_CHARS] if trace_error else None
        return "ok", int(result.get("tokens_in", 0) or 0), int(result.get("tokens_out", 0) or 0), err

    agent_reports = [r for r in reports if isinstance(r, AgentReport)]
    if not agent_reports:
        return "ok", 0, 0, None

    relevant = [r for r in agent_reports if agent is None or r.agent == agent] or agent_reports
    tokens_in = sum(r.tokens_in for r in relevant)
    tokens_out = sum(r.tokens_out for r in relevant)
    errors = [err for r in relevant for err in r.errors]
    error_text = "; ".join(errors)[:MAX_TRACE_ERROR_CHARS] if errors else None

    statuses = {r.status for r in relevant}
    if "failed" in statuses:
        status = "failed"
    elif "partial" in statuses:
        status = "partial"
    else:
        status = "ok"
    return status, tokens_in, tokens_out, error_text


def traced(
    node_name: str,
    *,
    agent: AgentName | None = None,
    trace_logger: TraceLogger | None = None,
) -> Callable[[Callable[..., dict[str, Any]]], Callable[..., dict[str, Any]]]:
    """Wrap a workflow node to measure runtime, write a JSONL trace, and enforce failure policy.

    When ``agent`` is set, exceptions are caught and converted into a failed
    ``AgentReport`` so sibling analysts are never crashed (invariant 6).
    When ``agent`` is ``None``, the failed trace line is written and the exception
    is re-raised.
    """

    def decorator(fn: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            active_logger = trace_logger or _current_trace_logger.get()
            started = time.perf_counter()
            status = "ok"
            tokens_in = 0
            tokens_out = 0
            error_text: str | None = None

            try:
                result = fn(*args, **kwargs)
            except Exception as exc:
                elapsed = time.perf_counter() - started
                status = "failed"
                error_text = f"{type(exc).__name__}: {exc}"[:MAX_TRACE_ERROR_CHARS]
                logger.exception("Node %s failed", node_name)
                if active_logger is not None:
                    active_logger.write(
                        node=node_name,
                        status=status,
                        seconds=elapsed,
                        tokens_in=0,
                        tokens_out=0,
                        error=error_text,
                    )
                if agent is not None:
                    return {
                        "reports": [
                            AgentReport(
                                agent=agent,
                                status="failed",
                                errors=[error_text],
                                latency_s=round(elapsed, 6),
                            )
                        ]
                    }
                raise

            elapsed = time.perf_counter() - started
            status, tokens_in, tokens_out, error_text = _extract_metrics(result, agent)
            if active_logger is not None:
                active_logger.write(
                    node=node_name,
                    status=status,
                    seconds=elapsed,
                    tokens_in=tokens_in,
                    tokens_out=tokens_out,
                    error=error_text,
                )
            return result

        return wrapper

    return decorator

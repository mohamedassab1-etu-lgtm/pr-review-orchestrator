"""Unit tests for JSONL trace logging and the `traced()` node wrapper."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from prreview.llm import FakeLLM, call_json
from prreview.observability.trace import (
    MAX_TRACE_ERROR_CHARS,
    TraceLogger,
    reset_current_trace_logger,
    set_current_trace_logger,
    traced,
)
from prreview.schemas import AgentReport


class _MiniOut(BaseModel):
    note: str


def test_traced_success_writes_jsonl_without_prompts_or_llm_outputs(tmp_path: Path) -> None:
    trace_logger = TraceLogger(tmp_path / "traces", run_id="run-1")
    secret_prompt = "SENSITIVE_PROMPT_MARKER_123"
    secret_output = "SENSITIVE_LLM_OUTPUT_MARKER_456"
    llm = FakeLLM([f'{{"note": "{secret_output}"}}'])

    @traced("dependency", agent="dependency", trace_logger=trace_logger)
    def run_dependency(_state: dict[str, Any]) -> dict[str, Any]:
        parsed = call_json(llm, secret_prompt, "user prompt text", _MiniOut)
        assert parsed.note == secret_output
        return {
            "reports": [
                AgentReport(
                    agent="dependency",
                    status="ok",
                    tokens_in=25,
                    tokens_out=12,
                    latency_s=0.1,
                )
            ]
        }

    result = run_dependency({})
    assert result["reports"][0].status == "ok"
    assert trace_logger.path.is_file()

    raw_text = trace_logger.path.read_text(encoding="utf-8")
    assert secret_prompt not in raw_text
    assert secret_output not in raw_text

    lines = raw_text.strip().splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["node"] == "dependency"
    assert row["status"] == "ok"
    assert row["tokens_in"] == 25
    assert row["tokens_out"] == 12
    assert row["seconds"] >= 0.0
    assert row["error"] is None


def test_traced_analyst_exception_returns_failed_report_and_truncates_error(tmp_path: Path) -> None:
    trace_logger = TraceLogger(tmp_path / "traces", run_id="run-2")
    long_msg = "X" * 800

    @traced("security", agent="security", trace_logger=trace_logger)
    def crashing_security(_state: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError(long_msg)

    result = crashing_security({})
    assert len(result["reports"]) == 1
    report = result["reports"][0]
    assert report.agent == "security"
    assert report.status == "failed"
    assert len(report.errors) == 1
    assert len(report.errors[0]) == MAX_TRACE_ERROR_CHARS

    row = json.loads(trace_logger.path.read_text(encoding="utf-8").strip())
    assert row["node"] == "security"
    assert row["status"] == "failed"
    assert row["tokens_in"] == 0
    assert row["tokens_out"] == 0
    assert len(row["error"]) == MAX_TRACE_ERROR_CHARS


def test_traced_non_analyst_exception_writes_trace_and_reraises(tmp_path: Path) -> None:
    trace_logger = TraceLogger(tmp_path / "traces", run_id="run-3")
    token = set_current_trace_logger(trace_logger)
    try:

        @traced("synthesize", agent=None)
        def crashing_synth(_state: dict[str, Any]) -> dict[str, Any]:
            raise ValueError("synthesis failure")

        with pytest.raises(ValueError, match="synthesis failure"):
            crashing_synth({})
    finally:
        reset_current_trace_logger(token)

    row = json.loads(trace_logger.path.read_text(encoding="utf-8").strip())
    assert row["node"] == "synthesize"
    assert row["status"] == "failed"
    assert "ValueError: synthesis failure" in row["error"]

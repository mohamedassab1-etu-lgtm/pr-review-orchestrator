"""Unit and optional integration tests for LLM wrapper, cache, retry, and budgets."""

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel, Field, ValidationError

from prreview.config import load_settings
from prreview.llm import FakeLLM, LLMCache, LLMError, LLMResponse, OllamaLLM, call_json
from prreview.observability.budget import BudgetExceeded, BudgetGuard


class _TriageOutput(BaseModel):
    verdict: str
    reason: str
    score: int = Field(ge=0, le=10)


class _StrictLongModel(BaseModel):
    field_01: int
    field_02: int
    field_03: int
    field_04: int
    field_05: int
    field_06: int
    field_07: int
    field_08: int
    field_09: int
    field_10: int
    field_11: int
    field_12: int
    field_13: int
    field_14: int
    field_15: int
    field_16: int


def test_ollama_llm_request_payload_and_usage() -> None:
    captured: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5-coder:7b",
                "message": {"role": "assistant", "content": '{"verdict":"ok","reason":"fine","score":5}'},
                "prompt_eval_count": 42,
                "eval_count": 17,
            },
        )

    llm = OllamaLLM(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:7b",
        temperature=0.0,
        num_ctx=4096,
        timeout_s=120.0,
        transport=httpx.MockTransport(handler),
    )
    schema = _TriageOutput.model_json_schema()
    resp = llm.chat("sys", "usr", json_schema=schema)

    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["body"]["options"] == {"temperature": 0.0, "num_ctx": 4096}
    assert captured["body"]["format"] == schema
    assert captured["body"]["stream"] is False
    assert resp.tokens_in == 42
    assert resp.tokens_out == 17


@pytest.mark.parametrize(
    "exc_factory",
    [
        lambda req: httpx.ReadTimeout("timed out", request=req),
        lambda req: httpx.ConnectError("connection refused", request=req),
    ],
)
def test_ollama_transport_errors_raise_llm_error_without_retry(exc_factory: Any) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise exc_factory(request)

    llm = OllamaLLM(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:7b",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMError):
        call_json(llm, "sys", "usr", _TriageOutput, max_retries=1)
    assert calls == 1


def test_ollama_http_500_raises_llm_error() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "server error"})

    llm = OllamaLLM(
        base_url="http://localhost:11434",
        model="qwen2.5-coder:7b",
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(LLMError, match="500"):
        call_json(llm, "sys", "usr", _TriageOutput, max_retries=1)


def test_call_json_valid_first_try() -> None:
    llm = FakeLLM(['{"verdict": "true_positive", "reason": "direct SQL concat", "score": 8}'])
    result = call_json(llm, "sys", "check snippet", _TriageOutput)
    assert result.verdict == "true_positive"
    assert result.score == 8
    assert len(llm.calls) == 1


def test_call_json_retries_once_with_truncated_error_then_succeeds() -> None:
    # Missing 16 required fields produces a Pydantic error message well over 500 chars.
    valid_payload = json.dumps({f"field_{idx:02d}": 1 for idx in range(1, 17)})
    llm = FakeLLM(["{}", valid_payload])

    result = call_json(llm, "sys", "base prompt", _StrictLongModel, max_retries=1)
    assert result.field_01 == 1
    assert len(llm.calls) == 2

    retry_prompt = llm.calls[1]["user"]
    marker = "Previous output failed validation:\n"
    suffix = "\nReturn valid JSON matching the schema."
    assert marker in retry_prompt
    error_part = retry_prompt.split(marker, 1)[1].split(suffix, 1)[0]
    assert len(error_part) == 500


def test_call_json_invalid_twice_raises_validation_error() -> None:
    llm = FakeLLM(["not json", '{"verdict": "ok"}'])
    with pytest.raises(ValidationError):
        call_json(llm, "sys", "usr", _TriageOutput, max_retries=1)
    assert len(llm.calls) == 2


def test_call_json_cache_hit_skips_second_llm_call(tmp_path: Path) -> None:
    cache = LLMCache(tmp_path / "llm_cache")
    llm = FakeLLM(['{"verdict": "ok", "reason": "cached", "score": 3}'])

    first = call_json(llm, "sys", "same prompt", _TriageOutput, cache=cache)
    second = call_json(llm, "sys", "same prompt", _TriageOutput, cache=cache)

    assert first == second
    assert len(llm.calls) == 1


def test_call_json_allows_overrun_response_then_blocks_next_call() -> None:
    budget = BudgetGuard(max_tokens=100, max_seconds=60.0)
    llm = FakeLLM(
        [
            LLMResponse(
                text='{"verdict": "ok", "reason": "first", "score": 2}',
                tokens_in=80,
                tokens_out=50,
                model="fake",
            ),
            '{"verdict": "ok", "reason": "second", "score": 2}',
        ]
    )

    first = call_json(llm, "sys", "prompt 1", _TriageOutput, budget=budget)
    assert first.reason == "first"
    assert budget.tokens_used == 130

    with pytest.raises(BudgetExceeded):
        call_json(llm, "sys", "prompt 2", _TriageOutput, budget=budget)
    assert len(llm.calls) == 1


@pytest.mark.integration
def test_ollama_integration_smoke() -> None:
    settings = load_settings()
    try:
        probe = httpx.get(f"{settings.llm_base_url.rstrip('/')}/api/tags", timeout=1.5)
    except httpx.RequestError as exc:
        pytest.skip(f"Ollama not reachable at {settings.llm_base_url}: {exc}")
    if probe.status_code != 200:
        pytest.skip(f"Ollama returned HTTP {probe.status_code} on /api/tags")

    llm = OllamaLLM.from_settings(settings)
    result = call_json(
        llm,
        "You return compact JSON only.",
        'Return {"verdict": "ok", "reason": "smoke", "score": 1}.',
        _TriageOutput,
    )
    assert isinstance(result, _TriageOutput)

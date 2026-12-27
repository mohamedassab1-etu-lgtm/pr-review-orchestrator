"""Offline tests of the Gemini client and of the automatic fallback to the local model."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel, ValidationError

from prreview.config import Settings, load_settings
from prreview.demo.check import evaluate
from prreview.llm import FakeLLM, LLMCache, LLMError, call_json
from prreview.llm_providers import gemini as gemini_module
from prreview.llm_providers.gemini import GeminiLLM
from prreview.llm_providers.router import LLMRoute, add_route_notices, build_route
from prreview.schemas import FinalReview
from prreview.web import status as web_status
from prreview.web.security import scrub_sensitive_text

KEY = "test-key-not-real"
GOOD = '{"answer": "ok"}'


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini_module, "OVERLOAD_RETRY_WAITS_S", (0.0, 0.0))


class Answer(BaseModel):
    answer: str


def _body(text: str = GOOD, finish: str = "STOP") -> dict[str, object]:
    return {
        "candidates": [
            {
                "content": {"parts": [{"text": "hidden", "thought": True}, {"text": text}]},
                "finishReason": finish,
            }
        ],
        "usageMetadata": {"promptTokenCount": 11, "candidatesTokenCount": 5, "thoughtsTokenCount": 2},
    }


def _gemini(handler: Callable[[httpx.Request], httpx.Response], key: str = KEY) -> GeminiLLM:
    return GeminiLLM(key, "gemini-test", transport=httpx.MockTransport(handler))


def _route(tmp_path: Path, primary: object, *local: str) -> tuple[LLMRoute, FakeLLM]:
    settings = Settings(llm_provider="gemini", llm_cache_dir=tmp_path / "cache")
    qwen = FakeLLM(list(local), model="qwen-test")
    route = build_route(settings, primary=primary, fallback_small=qwen, fallback_large=qwen)  # type: ignore[arg-type]
    assert route is not None
    return route, qwen


def test_gemini_request_shape_and_token_count() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_body())

    resp = _gemini(handler).chat("sys", "usr", json_schema=Answer.model_json_schema())
    assert (resp.text, resp.tokens_in, resp.tokens_out, resp.model) == (GOOD, 11, 7, "gemini-test")
    assert seen[0].headers["x-goog-api-key"] == KEY
    assert KEY not in str(seen[0].url)
    payload = json.loads(seen[0].content)
    assert payload["generationConfig"]["responseJsonSchema"] == Answer.model_json_schema()
    assert payload["systemInstruction"]["parts"][0]["text"] == "sys"


def _raise(exc: Exception) -> Callable[[httpx.Request], httpx.Response]:
    def handler(_request: httpx.Request) -> httpx.Response:
        raise exc

    return handler


FAILURES = [
    (lambda _r: httpx.Response(429, json={}), "rate limit"),
    (lambda _r: httpx.Response(400, text=f"API_KEY_INVALID {KEY}"), "API key refused"),
    (lambda _r: httpx.Response(403, json={}), "API key refused"),
    (lambda _r: httpx.Response(404, json={}), "model not found"),
    (lambda _r: httpx.Response(503, json={}), "server error"),
    (_raise(httpx.ConnectError("no dns")), "network problem"),
    (_raise(httpx.ConnectTimeout("no route")), "network problem"),
    (_raise(httpx.ReadTimeout("slow")), "timeout"),
    (lambda _r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}}), "blocked"),
    (lambda _r: httpx.Response(200, json=_body(finish="MAX_TOKENS")), "incomplete"),
    (lambda _r: httpx.Response(200, json=_body(text="not json")), "not valid JSON"),
]


@pytest.mark.parametrize(("handler", "reason"), FAILURES)
def test_every_gemini_failure_falls_back_to_the_local_model(
    tmp_path: Path, handler: Callable[[httpx.Request], httpx.Response], reason: str
) -> None:
    route, qwen = _route(tmp_path, _gemini(handler), GOOD)
    assert call_json(route.small, "s", "u", Answer, cache=route.cache).answer == "ok"
    assert len(qwen.calls) == 1
    assert route.small.model == "qwen-test"
    used, fallback = route.notices()
    assert used == "LLM used: qwen-test (1 answer(s))"
    assert reason in fallback and KEY not in fallback


@pytest.mark.parametrize(("code", "expected_calls"), [(503, 3), (429, 1), (400, 1)])
def test_only_overload_is_retried(code: int, expected_calls: int) -> None:
    calls: list[int] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(code, json={})

    with pytest.raises(LLMError):
        _gemini(handler).chat("s", "u")
    assert len(calls) == expected_calls


def test_missing_or_non_ascii_key_raises_llm_error() -> None:
    for key, reason in (("", "missing"), ("clé", "refused")):
        with pytest.raises(LLMError, match=reason):
            _gemini(lambda _r: httpx.Response(200, json=_body()), key=key).chat("s", "u")


def test_after_one_failure_gemini_is_not_called_again_in_the_same_review(tmp_path: Path) -> None:
    calls: list[int] = []

    def handler(_request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, json={})

    route, qwen = _route(tmp_path, _gemini(handler), GOOD, GOOD, GOOD)
    for llm, user in ((route.small, "a"), (route.small, "b"), (route.large, "c")):
        call_json(llm, "s", user, Answer, cache=route.cache)
    assert len(calls) == 1
    assert len(qwen.calls) == 3


def test_working_gemini_never_calls_the_local_model(tmp_path: Path) -> None:
    route, qwen = _route(tmp_path, _gemini(lambda _r: httpx.Response(200, json=_body())))
    call_json(route.small, "s", "u", Answer, cache=route.cache)
    assert qwen.calls == []
    assert route.small.model == "gemini-test"
    assert route.notices() == ["LLM used: gemini-test (1 answer(s))"]


def test_wrong_format_from_gemini_is_retried_by_the_local_model(tmp_path: Path) -> None:
    bad = _gemini(lambda _r: httpx.Response(200, json=_body(text='{"wrong": 1}')))
    route, qwen = _route(tmp_path, bad, GOOD)
    assert call_json(route.small, "s", "u", Answer, cache=route.cache).answer == "ok"
    assert len(qwen.calls) == 1
    assert "expected format" in route.notices()[1]


def test_fallback_answer_is_never_cached_as_a_gemini_answer(tmp_path: Path) -> None:
    down = _gemini(lambda _r: httpx.Response(503, json={}))
    route, _ = _route(tmp_path, down, GOOD)
    call_json(route.small, "s", "u", Answer, cache=route.cache)

    # Still down: the stored local answer is reused, without calling the local model.
    again, qwen = _route(tmp_path, down)
    call_json(again.small, "s", "u", Answer, cache=again.cache)
    assert qwen.calls == []

    # Gemini is back: it is really asked, the stored local answer is not served in its name.
    back, _ = _route(tmp_path, _gemini(lambda _r: httpx.Response(200, json=_body('{"answer": "gemini"}'))))
    assert call_json(back.small, "s", "u", Answer, cache=back.cache).answer == "gemini"


def test_both_models_down_raises_so_the_node_uses_its_template(tmp_path: Path) -> None:
    route, _ = _route(tmp_path, _gemini(lambda _r: httpx.Response(503, json={})))  # local: no script left
    with pytest.raises((LLMError, ValidationError)):
        call_json(route.small, "s", "u", Answer, cache=route.cache)
    assert "local model failed too" in route.notices()[0]


def test_ollama_provider_builds_no_route_and_bad_provider_is_refused() -> None:
    assert build_route(load_settings(env_file=None, environ={})) is None
    with pytest.raises(ValueError, match="LLM_PROVIDER"):
        load_settings(env_file=None, environ={"LLM_PROVIDER": "other"})


def test_key_is_hidden_in_repr_and_scrubbed_from_web_output() -> None:
    settings = load_settings(env_file=None, environ={"LLM_PROVIDER": "gemini", "GEMINI_API_KEY": KEY})
    assert KEY not in repr(settings)
    assert KEY not in scrub_sensitive_text(f"oops {KEY}", settings)


@pytest.mark.parametrize("existing", [[], ["NOT SANDBOXED: x"]])
def test_notices_are_added_to_json_and_markdown(tmp_path: Path, existing: list[str]) -> None:
    final = FinalReview(
        verdict="approve", impact_score=0, summary="s", findings=[], analysts={}, cost={}, notices=existing
    )
    section = "".join(f"- {n}\n" for n in existing)
    old = (f"## Notices\n{section}\n" if existing else "") + "## Run Metadata\nmeta\n"
    (tmp_path / "report.md").write_text(old, encoding="utf-8")
    add_route_notices(final, ["LLM used: m"], tmp_path)
    assert json.loads((tmp_path / "final.json").read_text())["notices"] == [*existing, "LLM used: m"]
    expected = f"## Notices\n{section}- LLM used: m\n\n## Run Metadata\nmeta\n"
    assert (tmp_path / "report.md").read_text(encoding="utf-8") == expected


@pytest.mark.parametrize(("code", "colour"), [(200, "green"), (429, "amber")])
def test_status_and_demo_check_report_gemini(monkeypatch: pytest.MonkeyPatch, code: int, colour: str) -> None:
    real_client = httpx.Client
    transport = httpx.MockTransport(lambda _r: httpx.Response(code, json={}))
    monkeypatch.setattr(web_status.httpx, "Client", lambda **kw: real_client(transport=transport, **kw))
    web_status.reset_status_cache()
    settings = dataclasses.replace(Settings(), llm_provider="gemini", gemini_api_key=KEY)
    gemini = web_status._check_gemini(settings)
    web_status.reset_status_cache()
    assert gemini["status"] == colour
    assert KEY not in json.dumps(gemini)
    items = evaluate(
        {"gemini": gemini}, model="m", port=1, port_free=True, missing_branches=[], missing_replays=[]
    )
    by_name = {item.name: item for item in items}
    assert by_name["Gemini API"].ok is (code == 200)
    assert by_name["Model warm"].ok is (code == 200)  # the local model may stay cold while Gemini works


def test_cache_class_keeps_plain_behaviour_for_gemini_answers(tmp_path: Path) -> None:
    ok = _gemini(lambda _r: httpx.Response(200, json=_body()))
    route, _ = _route(tmp_path, ok)
    call_json(route.small, "s", "u", Answer, cache=route.cache)
    key = LLMCache.make_key(
        model="gemini-test",
        system="s",
        user="u",
        params={"temperature": 0.0},
        json_schema=Answer.model_json_schema(),
    )
    stored = LLMCache(tmp_path / "cache").get(key)
    assert stored is not None and stored.model == "gemini-test"

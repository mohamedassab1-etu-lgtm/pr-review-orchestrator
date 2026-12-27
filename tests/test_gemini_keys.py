"""Several Gemini keys: switching, storing the reset time, and the `prreview keys` commands (no network)."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from typer.testing import CliRunner

from prreview import cli
from prreview.agentic.pacing import PacingTransport
from prreview.config import Settings, load_settings
from prreview.llm import LLMError
from prreview.llm_providers import gemini as gemini_module
from prreview.llm_providers.gemini import GeminiLLM
from prreview.llm_providers.keys import KeyBook, Stop, next_daily_reset, read_refusal
from prreview.web import status as web_status
from prreview.web.security import scrub_sensitive_text

ONE, TWO, THREE = "first-key-not-real-000", "second-key-not-real-00", "third-key-not-real-000"
NOW = datetime(2026, 12, 27, 11, 0, tzinfo=UTC)
RESET = datetime(2026, 12, 28, 8, 0, tzinfo=UTC)
MODEL = "gemini-test"


def quota(quota_id: str, delay: str = "20s") -> httpx.Response:
    details = [{"violations": [{"quotaId": quota_id}]}, {"retryDelay": delay}]
    return httpx.Response(429, json={"error": {"details": details}})


def daily() -> httpx.Response:
    return quota("GenerateRequestsPerDayPerProjectPerModel-FreeTier", "74578s")


def minute() -> httpx.Response:
    return quota("GenerateRequestsPerMinutePerProjectPerModel-FreeTier")


def wrong_key() -> httpx.Response:
    return httpx.Response(400, text="API_KEY_INVALID")


def good() -> httpx.Response:
    part = {"content": {"parts": [{"text": "ok"}]}, "finishReason": "STOP"}
    return httpx.Response(200, json={"candidates": [part]})


class Google:
    """Fake server: one answer per key, and a clock that the tests move."""

    def __init__(self, **answers: Callable[[], httpx.Response]) -> None:
        self.answers = {{"one": ONE, "two": TWO, "three": THREE}[k]: v for k, v in answers.items()}
        self.asked: list[str] = []
        self.now = NOW

    def __call__(self, request: httpx.Request) -> httpx.Response:
        key = request.headers["x-goog-api-key"]
        self.asked.append(key)
        return self.answers[key]()

    def client(self, path: Path | None, *keys: str, wait: float = 0.0) -> GeminiLLM:
        book = KeyBook(path, clock=lambda: self.now)
        transport = httpx.MockTransport(self)
        return GeminiLLM("", MODEL, transport=transport, extra_keys=keys, book=book, quota_wait_s=wait)


def test_daily_reset_is_midnight_in_california_in_winter_and_summer() -> None:
    assert next_daily_reset(NOW) == RESET
    assert next_daily_reset(datetime(2026, 7, 1, 6, 59, tzinfo=UTC)) == datetime(2026, 7, 1, 7, tzinfo=UTC)
    assert next_daily_reset(RESET) == RESET + timedelta(days=1)


@pytest.mark.parametrize(
    ("response", "kind", "until"),
    [
        (daily(), "daily_limit", RESET),
        (minute(), "minute_limit", NOW + timedelta(seconds=21)),
        (httpx.Response(429, text="not json"), "minute_limit", NOW + timedelta(seconds=60)),
        (
            httpx.Response(429, json={"error": {"details": "odd"}}),
            "minute_limit",
            NOW + timedelta(seconds=60),
        ),
        (quota("PerMinute", "999999s"), "minute_limit", NOW + timedelta(seconds=60)),
        (wrong_key(), "refused", NOW + timedelta(hours=1)),
        (httpx.Response(403, json={}), "refused", NOW + timedelta(hours=1)),
    ],
)
def test_refusals_are_understood(response: httpx.Response, kind: str, until: datetime) -> None:
    assert read_refusal(response, NOW) == Stop(kind, until)  # type: ignore[arg-type]


@pytest.mark.parametrize("code", [200, 400, 404, 500, 503])
def test_other_answers_do_not_stop_a_key(code: int) -> None:
    assert read_refusal(httpx.Response(code, json={}), NOW) is None


def test_rolls_between_keys_when_a_minute_is_full_and_waits_only_when_all_are(tmp_path: Path) -> None:
    google = Google(one=good, two=daily, three=good)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        google.now += timedelta(seconds=seconds)

    def client() -> GeminiLLM:  # a new one each time: reviews are separate processes sharing two files
        pacing = PacingTransport(
            tmp_path / "times.json",
            send=google,
            per_minute=2,
            clock=lambda: google.now.timestamp(),
            sleep=sleep,
        )
        book = KeyBook(tmp_path / "keys.json", clock=lambda: google.now)
        return GeminiLLM(
            "",
            MODEL,
            transport=pacing,
            extra_keys=(ONE, TWO, THREE),
            book=book,
            wait_of=pacing.seconds_until_free,
        )

    for _ in range(4):
        client().chat("s", "u")
        google.now += timedelta(seconds=10)
    # Key 1 is full after two requests. Key 2 has no request left today: asked once, then skipped.
    assert google.asked == [ONE, ONE, TWO, THREE, THREE] and waits == []
    client().chat("s", "u")  # keys 1 and 3 are full: wait for key 1, which is free first
    assert waits == [20.0] and google.asked[-1] == ONE
    google.now += timedelta(seconds=60)
    client().chat("s", "u")
    assert google.asked[-1] == ONE and google.asked.count(TWO) == 1 and len(waits) == 1


@pytest.mark.parametrize("problem", [daily, minute, wrong_key])
def test_next_key_takes_over_in_the_same_request(problem: Callable[[], httpx.Response]) -> None:
    google = Google(one=problem, two=good)
    assert google.client(None, ONE, TWO).chat("s", "u").text == "ok"
    assert google.asked == [ONE, TWO]


def test_stopped_key_is_left_alone_until_its_reset_even_by_another_review(tmp_path: Path) -> None:
    google, path = Google(one=daily, two=good), tmp_path / "keys.json"
    google.client(path, ONE, TWO).chat("s", "u")
    google.now = RESET - timedelta(seconds=1)
    google.client(path, ONE, TWO).chat("s", "u")  # a new client reads the file
    assert google.asked == [ONE, TWO, TWO]
    google.now, google.answers[ONE] = RESET, good
    google.client(path, ONE, TWO).chat("s", "u")
    assert google.asked[-1] == ONE
    text = path.read_text(encoding="utf-8")
    assert "2026-12-28T08:00:00+00:00" in text and ONE not in text and TWO not in text


def test_all_keys_stopped_gives_one_error_and_then_no_request(tmp_path: Path) -> None:
    google = Google(one=daily, two=wrong_key, three=daily)
    client = google.client(tmp_path / "keys.json", ONE, TWO, THREE)
    for _ in range(2):
        with pytest.raises(LLMError, match="next key usable at"):
            client.chat("s", "u")
    assert google.asked == [ONE, TWO, THREE]


def test_overload_and_network_do_not_stop_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(gemini_module, "OVERLOAD_RETRY_WAITS_S", (0.0,))
    google = Google(one=lambda: httpx.Response(503, json={}), two=good)
    client = google.client(None, ONE, TWO)
    with pytest.raises(LLMError, match="server error"):
        client.chat("s", "u")
    google.answers[ONE] = good
    assert client.chat("s", "u").text == "ok" and TWO not in google.asked


def test_waits_once_when_every_key_is_at_its_minute_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    google = Google(one=minute, two=minute)
    waits: list[float] = []

    def sleep(seconds: float) -> None:
        waits.append(seconds)
        google.now += timedelta(seconds=seconds)

    monkeypatch.setattr(gemini_module.time, "sleep", sleep)
    with pytest.raises(LLMError, match="rate limit"):
        google.client(None, ONE, TWO, wait=65.0).chat("s", "u")
    assert len(waits) == 1 and 21 <= waits[0] < 22 and google.asked == [ONE, TWO, ONE, TWO]


def test_unreadable_state_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "keys.json"
    for broken in ("{", "[]", '{"a": 1}', '{"a": {"kind": "refused", "until": "x"}}'):
        path.write_text(broken, encoding="utf-8")
        assert KeyBook(path).pick([ONE], MODEL) == ONE


def test_settings_read_numbered_keys_in_order_and_hide_them() -> None:
    env = {"GEMINI_API_KEY_10": THREE, "GEMINI_API_KEY_2": TWO, "GEMINI_API_KEY": ONE}
    settings = load_settings(env_file=None, environ={**env, "GEMINI_API_KEY_3": " ", "GEMINI_API_KEY_4": ONE})
    assert settings.gemini_keys == (ONE, TWO, THREE)
    assert not any(k in repr(settings) for k in (ONE, TWO, THREE))
    assert scrub_sensitive_text(f"a {TWO} b {THREE}", settings).count("[REDACTED]") == 2


def test_status_page_names_the_key_in_use_and_the_reset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, real = httpx.MockTransport(lambda _r: httpx.Response(200, json={})), httpx.Client
    monkeypatch.setattr(web_status.httpx, "Client", lambda **kw: real(transport=transport, **kw))
    settings = Settings(gemini_api_key=ONE, gemini_extra_keys=(TWO,), llm_cache_dir=tmp_path)
    book = KeyBook(tmp_path / "gemini_keys.json")
    stop = Stop("daily_limit", datetime.now(tz=UTC) + timedelta(hours=2))
    web_status.reset_status_cache()
    book.stop(ONE, settings.gemini_model, stop)
    assert "key 2 of 2" in web_status._check_gemini(settings)["detail"]
    book.stop(TWO, settings.gemini_model, stop)
    result: dict[str, Any] = web_status._check_gemini(settings)
    web_status.reset_status_cache()
    assert result["status"] == "amber" and "all 2 key(s) stopped, next one at" in result["detail"]


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Google]:
    """A folder with its own `.env`, and `prreview keys` connected to the fake server."""
    google = Google(one=good, two=good, three=wrong_key)
    google.now = datetime.now(tz=UTC)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    (tmp_path / ".env").write_text(f"# note\nGEMINI_API_KEY={ONE}\nLLM_TEMPERATURE=0\n", encoding="utf-8")
    real = GeminiLLM.from_settings
    monkeypatch.setattr(
        GeminiLLM, "from_settings", lambda s, **_kw: real(s, transport=httpx.MockTransport(google))
    )
    return tmp_path, google


def test_keys_add_saves_a_working_key_and_never_shows_it(project: tuple[Path, Google]) -> None:
    folder, google = project
    result = CliRunner().invoke(cli.app, ["keys", "add"], input=f"{TWO}\n")
    text = (folder / ".env").read_text(encoding="utf-8")
    assert result.exit_code == 0 and TWO not in result.output
    assert f"GEMINI_API_KEY_2={TWO}" in text and f"GEMINI_API_KEY={ONE}" in text and "# note" in text
    for bad in (THREE, "short"):  # refused by Google, or not a key at all
        assert CliRunner().invoke(cli.app, ["keys", "add"], input=f"{bad}\n").exit_code == 1
    assert (folder / ".env").read_text(encoding="utf-8") == text
    google.answers[ONE] = daily
    shown = CliRunner().invoke(cli.app, ["keys", "check"])
    assert "key 1: daily limit reached" in shown.output and "key 2: works" in shown.output
    asked = google.asked.count(ONE)
    CliRunner().invoke(cli.app, ["keys", "check"])
    assert google.asked.count(ONE) == asked  # it waits for its reset, so it is not called again
    assert len(json.loads((folder / ".cache/llm/gemini_keys.json").read_text())) >= 1

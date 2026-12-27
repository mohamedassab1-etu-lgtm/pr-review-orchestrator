"""Gemini API client implementing the `LLM` protocol of `prreview.llm`."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from typing import Any

import httpx

from prreview.config import Settings
from prreview.llm import LLMError, LLMResponse
from prreview.llm_providers.keys import KEY_FILE, REFUSED_PAUSE, KeyBook, Stop, WaitOf, read_refusal

logger = logging.getLogger(__name__)

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
CONNECT_TIMEOUT_S = 5.0  # no network must be noticed quickly; only the answer itself may be slow
# Design note: "overloaded" (HTTP 503) is frequent and usually gone after a second or two, so it gets
# two short retries. Quota and key errors go to the next key instead; network errors are not retried.
OVERLOAD_RETRY_WAITS_S = (1.0, 3.0)


def describe_http_error(response: httpx.Response) -> str:
    """Turn a Gemini HTTP error into a short reason (never the raw body, never the key)."""
    code = response.status_code
    if code == 429:
        return "rate limit reached (HTTP 429)"
    # Google answers 400 (not 401) for a wrong key, so the body must be checked too.
    if code in (401, 403) or (code == 400 and "API_KEY_INVALID" in response.text):
        return f"API key refused (HTTP {code})"
    if code == 404:
        return "model not found (HTTP 404)"
    if code >= 500:
        return f"Gemini server error (HTTP {code})"
    return f"request refused (HTTP {code})"


class GeminiLLM:
    """Gemini `generateContent` client using `httpx` with structured JSON schema output."""

    def __init__(
        self,
        api_key: str,
        model: str,
        temperature: float = 0.0,
        timeout_s: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        *,
        extra_keys: Sequence[str] = (),
        book: KeyBook | None = None,
        quota_wait_s: float = 0.0,
        wait_of: WaitOf | None = None,
    ) -> None:
        self._keys = tuple(k for k in (api_key, *extra_keys) if k)
        self._book = book or KeyBook()
        self._wait_of = wait_of  # seconds before a key has a free place in its minute
        self._quota_wait_s = quota_wait_s  # longest pause accepted when every key is stopped
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        transport: httpx.BaseTransport | None = None,
        quota_wait_s: float = 0.0,
        wait_of: WaitOf | None = None,
    ) -> GeminiLLM:
        """Construct a `GeminiLLM` from `Settings`."""
        return cls(
            api_key="",
            extra_keys=settings.gemini_keys,
            book=KeyBook(settings.llm_cache_dir / KEY_FILE),
            quota_wait_s=quota_wait_s,
            wait_of=wait_of,
            model=settings.gemini_model,
            temperature=settings.llm_temperature,
            timeout_s=float(settings.gemini_timeout_s),
            transport=transport,
        )

    @property
    def params(self) -> dict[str, Any]:
        """Model inference parameters included in cache keys."""
        return {"temperature": self.temperature}

    def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        """Send one request; every failure becomes an `LLMError` so the router can fall back."""
        if not self._keys:
            raise LLMError("API key missing (GEMINI_API_KEY)")
        config: dict[str, Any] = {"temperature": self.temperature}
        if json_schema is not None:
            config["responseMimeType"] = "application/json"
            config["responseJsonSchema"] = json_schema
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": config,
        }
        response = self._send(payload)
        if response.status_code != 200:
            raise LLMError(describe_http_error(response))
        return self._parse(response, expect_json=json_schema is not None)

    def _send(self, payload: dict[str, Any]) -> httpx.Response:
        """Send with the first usable key; when a key is stopped, go on with the next one."""
        reason = ""
        waited = False
        while True:  # ends: each turn stops one key, returns, raises, or uses the only pause
            key = self._book.pick(self._keys, self.model, self._wait_of)
            if key is None:
                pause = self._pause_until_release()
                if waited or pause > self._quota_wait_s:
                    raise LLMError(self._all_stopped(reason))
                logger.warning("Every Gemini key is stopped; waiting %.0f s", pause)
                waited = True
                time.sleep(pause + 0.05)
                continue
            if not key.isascii():  # it cannot even be sent as a header
                stop: Stop | None = Stop("refused", self._book.clock() + REFUSED_PAUSE)
                reason = "API key refused (invalid characters)"
            else:
                response = self._post_with_retries(payload, key)
                stop = read_refusal(response, self._book.clock())
                reason = describe_http_error(response)
            if stop is None:
                return response
            self._book.stop(key, self.model, stop)
            logger.warning("Gemini key %d stopped: %s", self._keys.index(key) + 1, stop.describe())

    def _pause_until_release(self) -> float:
        release = self._book.next_release(self._keys, self.model)
        return max(0.0, (release - self._book.clock()).total_seconds()) if release else 0.0

    def _all_stopped(self, reason: str) -> str:
        """Reason shown in the report when no key is left."""
        release = self._book.next_release(self._keys, self.model)
        when = f"; next key usable at {release.astimezone():%Y-%m-%d %H:%M}" if release else ""
        return f"{reason or 'every API key is stopped (rate limit or refused)'}{when}"

    def _post_with_retries(self, payload: dict[str, Any], key: str) -> httpx.Response:
        response = self._post(payload, key)
        for wait_s in OVERLOAD_RETRY_WAITS_S:
            if response.status_code != 503:
                break
            time.sleep(wait_s)
            response = self._post(payload, key)
        return response

    def check_key(self, key: str) -> Stop | None:
        """Send one very small request with this key (it costs 1 request) and store what it shows."""
        payload = {
            "contents": [{"role": "user", "parts": [{"text": "Answer: ok"}]}],
            "generationConfig": {"maxOutputTokens": 5},
        }
        response = self._post_with_retries(payload, key)
        stop = read_refusal(response, self._book.clock())
        if stop is not None:
            self._book.stop(key, self.model, stop)
        elif response.status_code != 200:
            raise LLMError(describe_http_error(response))
        else:
            self._book.clear(key, self.model)
        return stop

    def _post(self, payload: dict[str, Any], key: str) -> httpx.Response:
        timeout = httpx.Timeout(self.timeout_s, connect=min(CONNECT_TIMEOUT_S, self.timeout_s))
        try:
            with httpx.Client(timeout=timeout, transport=self._transport) as client:
                # The key travels in a header, never in the URL (URLs end up in logs).
                return client.post(
                    f"{GEMINI_BASE_URL}/models/{self.model}:generateContent",
                    json=payload,
                    headers={"x-goog-api-key": key},
                )
        except httpx.ConnectTimeout as exc:
            raise LLMError("cannot reach the Gemini API (network problem)") from exc
        except httpx.TimeoutException as exc:
            raise LLMError(f"no answer after {self.timeout_s:.0f} s (timeout)") from exc
        except httpx.RequestError as exc:
            raise LLMError("cannot reach the Gemini API (network problem)") from exc
        except UnicodeEncodeError as exc:  # a key with non-ASCII characters cannot be a header
            raise LLMError("API key refused (invalid characters)") from exc

    def _parse(self, response: httpx.Response, *, expect_json: bool) -> LLMResponse:
        try:
            body = response.json()
            candidate = body["candidates"][0]
            finish = candidate.get("finishReason", "STOP")
            parts = candidate["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            usage = body.get("usageMetadata") or {}
            tokens_in = int(usage.get("promptTokenCount") or 0)
            # Thinking tokens are generated (and billed) like output tokens, so count them.
            tokens_out = int(usage.get("candidatesTokenCount") or 0) + int(
                usage.get("thoughtsTokenCount") or 0
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
            raise LLMError("empty, blocked or malformed answer") from exc
        if finish != "STOP" or not text.strip():
            raise LLMError("incomplete or blocked answer")
        if expect_json:
            try:
                json.loads(text)
            except ValueError as exc:
                raise LLMError("answer is not valid JSON") from exc
        return LLMResponse(text=text, tokens_in=tokens_in, tokens_out=tokens_out, model=self.model)

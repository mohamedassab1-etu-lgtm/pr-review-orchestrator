"""Gemini API client implementing the `LLM` protocol of `prreview.llm`."""

from __future__ import annotations

import json
import time
from typing import Any

import httpx

from prreview.config import Settings
from prreview.llm import LLMError, LLMResponse

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"
CONNECT_TIMEOUT_S = 5.0  # no network must be noticed quickly; only the answer itself may be slow
# Design note: "overloaded" (HTTP 503) is frequent and usually gone after a second or two, so it gets
# two short retries. Other errors (quota, key, network) would not heal that fast: no retry.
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
    ) -> None:
        self._api_key = api_key
        self.model = model
        self.temperature = temperature
        self.timeout_s = timeout_s
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Settings, *, transport: httpx.BaseTransport | None = None) -> GeminiLLM:
        """Construct a `GeminiLLM` from `Settings`."""
        return cls(
            api_key=settings.gemini_api_key,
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
        if not self._api_key:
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
        response = self._post(payload)
        for wait_s in OVERLOAD_RETRY_WAITS_S:
            if response.status_code != 503:
                break
            time.sleep(wait_s)
            response = self._post(payload)
        if response.status_code != 200:
            raise LLMError(describe_http_error(response))
        return self._parse(response, expect_json=json_schema is not None)

    def _post(self, payload: dict[str, Any]) -> httpx.Response:
        timeout = httpx.Timeout(self.timeout_s, connect=min(CONNECT_TIMEOUT_S, self.timeout_s))
        try:
            with httpx.Client(timeout=timeout, transport=self._transport) as client:
                # The key travels in a header, never in the URL (URLs end up in logs).
                return client.post(
                    f"{GEMINI_BASE_URL}/models/{self.model}:generateContent",
                    json=payload,
                    headers={"x-goog-api-key": self._api_key},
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

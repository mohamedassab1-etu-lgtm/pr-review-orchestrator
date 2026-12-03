"""LLM client interface, Ollama adapter, disk cache, FakeLLM, and `call_json`."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from prreview.config import Settings
from prreview.observability.budget import BudgetGuard

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)

MAX_RETRY_ERROR_CHARS = 500


class LLMError(Exception):
    """Raised when an LLM transport or server call fails (not retried by `call_json`)."""


@dataclass(frozen=True)
class LLMResponse:
    """Text response and token accounting returned by an LLM call."""

    text: str
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""


class LLM(Protocol):
    """Minimal protocol implemented by real and fake LLM backends (decision D3)."""

    model: str

    def chat(
        self,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse: ...


class OllamaLLM:
    """Local Ollama `/api/chat` client using `httpx` with structured JSON schema output."""

    def __init__(
        self,
        base_url: str,
        model: str,
        temperature: float = 0.0,
        num_ctx: int = 4096,
        timeout_s: float = 300.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.num_ctx = num_ctx
        self.timeout_s = timeout_s
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        use_large: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> OllamaLLM:
        """Construct an `OllamaLLM` from `Settings` (small model by default)."""
        model = settings.llm_model_large if use_large else settings.llm_model_small
        return cls(
            base_url=settings.llm_base_url,
            model=model,
            temperature=settings.llm_temperature,
            num_ctx=settings.llm_num_ctx,
            timeout_s=float(settings.llm_timeout_s),
            transport=transport,
        )

    @property
    def params(self) -> dict[str, Any]:
        """Model inference parameters included in cache keys."""
        return {"temperature": self.temperature, "num_ctx": self.num_ctx}

    def chat(
        self,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Send a non-streaming chat completion request to Ollama `/api/chat`."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": {
                "temperature": self.temperature,
                "num_ctx": self.num_ctx,
            },
        }
        if json_schema is not None:
            payload["format"] = json_schema

        url = f"{self.base_url}/api/chat"
        try:
            with httpx.Client(timeout=self.timeout_s, transport=self._transport) as client:
                response = client.post(url, json=payload)
        except httpx.TimeoutException as exc:
            raise LLMError(f"Ollama request timed out after {self.timeout_s}s: {exc}") from exc
        except httpx.RequestError as exc:
            raise LLMError(f"Ollama connection error: {exc}") from exc

        if response.status_code != 200:
            raise LLMError(f"Ollama returned HTTP {response.status_code}")

        try:
            body = response.json()
            text = body["message"]["content"]
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"Malformed Ollama response payload: {exc}") from exc

        if not isinstance(text, str):
            raise LLMError("Ollama response message.content is not a string")

        return LLMResponse(
            text=text,
            tokens_in=int(body.get("prompt_eval_count", 0) or 0),
            tokens_out=int(body.get("eval_count", 0) or 0),
            model=str(body.get("model", self.model)),
        )


@dataclass
class FakeLLM:
    """Deterministic fake LLM returning scripted responses for offline tests."""

    responses: Sequence[str | LLMResponse]
    model: str = "fake-llm"
    params: dict[str, Any] = field(default_factory=lambda: {"temperature": 0.0})
    calls: list[dict[str, Any]] = field(default_factory=list)
    _index: int = 0

    def chat(
        self,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        self.calls.append({"system": system, "user": user, "json_schema": json_schema})
        if self._index >= len(self.responses):
            raise LLMError("FakeLLM exhausted scripted responses")
        item = self.responses[self._index]
        self._index += 1
        if isinstance(item, LLMResponse):
            return item
        return LLMResponse(text=item, tokens_in=10, tokens_out=5, model=self.model)


class LLMCache:
    """File-backed cache keyed by SHA-256 of `(prompt, model, params, schema)`."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = Path(cache_dir)

    @staticmethod
    def make_key(
        *,
        model: str,
        system: str,
        user: str,
        params: dict[str, Any],
        json_schema: dict[str, Any],
    ) -> str:
        payload = {
            "model": model,
            "system": system,
            "user": user,
            "params": params,
            "json_schema": json_schema,
        }
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get(self, key: str) -> LLMResponse | None:
        path = self.cache_dir / f"{key}.json"
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        return LLMResponse(
            text=str(data["text"]),
            tokens_in=int(data.get("tokens_in", 0)),
            tokens_out=int(data.get("tokens_out", 0)),
            model=str(data.get("model", "")),
        )

    def put(self, key: str, response: LLMResponse) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path = self.cache_dir / f"{key}.json"
        payload = {
            "text": response.text,
            "tokens_in": response.tokens_in,
            "tokens_out": response.tokens_out,
            "model": response.model,
        }
        path.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")


def call_json(
    llm: LLM,
    system: str,
    user: str,
    schema: type[T],
    max_retries: int = 1,
    *,
    cache: LLMCache | None = None,
    budget: BudgetGuard | None = None,
    params: dict[str, Any] | None = None,
) -> T:
    """Call an LLM for JSON output, validate with Pydantic, and retry once on error.

    Args:
        llm: Backend implementing ``LLM`` protocol.
        system: System prompt text.
        user: User prompt text.
        schema: Pydantic ``BaseModel`` class to validate JSON output against.
        max_retries: Number of retries on ``ValidationError`` (default 1 per invariant 7).
        cache: Optional disk cache keyed by prompt, model, params, and schema.
        budget: Optional ``BudgetGuard`` checked before each call and updated after.
        params: Optional parameter mapping folded into the cache key.

    Returns:
        Validated instance of ``schema``.

    Raises:
        BudgetExceeded: If the token or time budget is already exhausted before calling.
        LLMError: If the underlying transport/server call fails (not retried).
        ValidationError: If validation still fails after ``max_retries`` retries.
    """
    if budget is not None:
        budget.check_before_call()

    json_schema = schema.model_json_schema()
    effective_params = params if params is not None else dict(getattr(llm, "params", {}))
    cache_key = (
        LLMCache.make_key(
            model=llm.model,
            system=system,
            user=user,
            params=effective_params,
            json_schema=json_schema,
        )
        if cache is not None
        else None
    )

    started = time.perf_counter()
    if cache is not None and cache_key is not None:
        cached = cache.get(cache_key)
        if cached is not None:
            parsed = schema.model_validate_json(cached.text)
            logger.info(
                "llm_call model=%s cached=true tokens_in=0 tokens_out=0 latency_s=%.4f",
                llm.model,
                time.perf_counter() - started,
            )
            return parsed

    current_user = user
    total_in = 0
    total_out = 0

    for attempt in range(max_retries + 1):
        if budget is not None:
            budget.check_before_call()

        # Design note: LLMError (network/timeout/HTTP 500) propagates immediately;
        # only schema/JSON ValidationError triggers the bounded retry (invariant 7).
        resp = llm.chat(system=system, user=current_user, json_schema=json_schema)
        total_in += resp.tokens_in
        total_out += resp.tokens_out
        if budget is not None:
            budget.record_tokens(resp.tokens_in, resp.tokens_out)

        try:
            parsed = schema.model_validate_json(resp.text)
        except ValidationError as exc:
            if attempt < max_retries:
                truncated_error = str(exc)[:MAX_RETRY_ERROR_CHARS]
                current_user = (
                    f"{user}\n\nPrevious output failed validation:\n{truncated_error}\n"
                    "Return valid JSON matching the schema."
                )
                continue
            logger.warning(
                "llm_call_failed model=%s attempts=%d tokens_in=%d tokens_out=%d latency_s=%.4f",
                llm.model,
                attempt + 1,
                total_in,
                total_out,
                time.perf_counter() - started,
            )
            raise

        if cache is not None and cache_key is not None:
            cache.put(cache_key, resp)
        logger.info(
            "llm_call model=%s cached=false attempts=%d tokens_in=%d tokens_out=%d latency_s=%.4f",
            llm.model,
            attempt + 1,
            total_in,
            total_out,
            time.perf_counter() - started,
        )
        return parsed

    raise AssertionError("unreachable")  # pragma: no cover

"""Gemini first, local Qwen when Gemini fails: one `LLMRoute` per review.

Design note (D3): the first Gemini failure of a review switches the REST of that review to the local
model, so a dead network costs one timeout and not one per call. The next review tries Gemini again.
The route lives outside `graph.py` and `llm_steps/` (frozen): `run_review` already accepts any object
that follows the `LLM` protocol. The evaluation code never builds a route, so it still uses Qwen only.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, cast

from prreview.config import Settings
from prreview.llm import LLM, LLMCache, LLMError, LLMResponse, OllamaLLM
from prreview.llm_providers.gemini import GeminiLLM
from prreview.llm_providers.local_server import LocalOllamaServer
from prreview.schemas import FinalReview

logger = logging.getLogger(__name__)

RETRY_MARKER = "\n\nPrevious output failed validation:"  # added by `prreview.llm.call_json`
USED_PREFIX = "LLM used: "
FALLBACK_PREFIX = "LLM fallback: "


@dataclass
class RouteState:
    """What happened during one review (shared by the small and large roles)."""

    down_reason: str | None = None
    fallback_error: str | None = None
    last_model: str | None = None
    last_fallback_key: str | None = None
    answers: Counter[str] = field(default_factory=Counter)

    def record(self, model: str) -> None:
        self.last_model = model
        self.answers[model] += 1


class FallbackLLM:
    """`LLM` that asks the primary model first and the local model after the first failure."""

    def __init__(
        self,
        primary: LLM,
        fallback: LLM,
        state: RouteState,
        cache: LLMCache,
        server: LocalOllamaServer | None = None,
    ) -> None:
        self._primary = primary
        self._fallback = fallback
        self._state = state
        self._cache = cache
        self._server = server

    @property
    def model(self) -> str:
        """Model of the last answer after a failure, so evidence names the model that really spoke."""
        if self._state.down_reason is None:
            return self._primary.model
        return self._state.last_model or self._fallback.model

    @property
    def params(self) -> dict[str, Any]:
        """Parameters matching `model`, so cache keys of the two models never mix."""
        active = self._primary if self.model == self._primary.model else self._fallback
        return dict(getattr(active, "params", {}))

    def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        """Ask the primary model, or the local one if the primary failed during this review."""
        state = self._state
        state.last_fallback_key = None
        if state.down_reason is None and RETRY_MARKER in user:
            # `call_json` rejected the first Gemini answer: let the other model do the retry.
            self._switch("answer did not match the expected format")
        if state.down_reason is None:
            try:
                response = self._primary.chat(system, user, json_schema=json_schema)
            except LLMError as exc:
                self._switch(str(exc))
            else:
                state.record(self._primary.model)
                return response
        return self._ask_fallback(system, user, json_schema)

    def _switch(self, reason: str) -> None:
        self._state.down_reason = reason
        logger.warning("%s unavailable: %s; using %s", self._primary.model, reason, self._fallback.model)

    def _ask_fallback(self, system: str, user: str, json_schema: dict[str, Any] | None) -> LLMResponse:
        key = LLMCache.make_key(
            model=self._fallback.model,
            system=system,
            user=user,
            params=dict(getattr(self._fallback, "params", {})),
            json_schema=json_schema or {},
        )
        cached = self._cache.get(key)
        if cached is not None:
            self._state.record(self._fallback.model)
            self._state.last_fallback_key = key
            return replace(cached, tokens_in=0, tokens_out=0)
        if self._state.fallback_error is not None:
            # It already failed in this review: do not wait for it again.
            raise LLMError(self._state.fallback_error)
        try:
            if self._server is not None:
                self._server.ensure_running()
            response = self._fallback.chat(system, user, json_schema=json_schema)
        except LLMError as exc:
            self._state.fallback_error = str(exc)
            raise
        self._state.record(self._fallback.model)
        self._state.last_fallback_key = key
        return response


class RoutedCache(LLMCache):
    """Disk cache that files each answer under the model that wrote it.

    `call_json` computes the key BEFORE calling the model. Without this class, a Qwen answer given
    during an outage would be stored as a Gemini answer and served later as if Gemini had written it.
    """

    def __init__(self, cache_dir: Path, state: RouteState) -> None:
        super().__init__(cache_dir)
        self._state = state

    def get(self, key: str) -> LLMResponse | None:
        hit = super().get(key)
        if hit is not None:
            self._state.record(hit.model)
        return hit

    def put(self, key: str, response: LLMResponse) -> None:
        super().put(self._state.last_fallback_key or key, response)


@dataclass
class LLMRoute:
    """Everything `run_review` needs, plus the notices that say which model answered."""

    small: LLM
    large: LLM
    cache: RoutedCache
    state: RouteState
    primary_model: str
    server: LocalOllamaServer | None = None

    def close(self) -> None:
        """Stop the local server if this review had to start it."""
        if self.server is not None:
            self.server.stop()

    def notices(self) -> list[str]:
        """Return the lines added to the report: models used, and the reason of a fallback."""
        lines: list[str] = []
        if self.state.answers:
            used = ", ".join(f"{m} ({n} answer(s))" for m, n in sorted(self.state.answers.items()))
            lines.append(USED_PREFIX + used)
        if self.state.down_reason is not None:
            if self.state.fallback_error is not None:
                tail = f"the local model failed too ({self.state.fallback_error}); some texts are templates."
            elif self.server is not None and self.server.started:
                tail = "Ollama was off, so it was started and the local model took over."
            else:
                tail = "the local model took over."
            lines.append(
                f"{FALLBACK_PREFIX}{self.primary_model} unavailable: {self.state.down_reason}; {tail}"
            )
        return lines


def build_route(
    settings: Settings,
    *,
    primary: LLM | None = None,
    fallback_small: LLM | None = None,
    fallback_large: LLM | None = None,
    server: LocalOllamaServer | None = None,
) -> LLMRoute | None:
    """Build the Gemini route, or return `None` when `LLM_PROVIDER` is not `gemini` (Ollama only)."""
    if settings.llm_provider.lower() != "gemini":
        return None
    state = RouteState()
    main = primary or GeminiLLM.from_settings(settings)
    local_small = fallback_small or OllamaLLM.from_settings(settings, use_large=False)
    local_large = fallback_large or OllamaLLM.from_settings(settings, use_large=True)
    if server is None and fallback_small is None:
        server = LocalOllamaServer.from_settings(settings)
    plain_cache = LLMCache(settings.llm_cache_dir)
    # cast: `LLM.model` is declared as a plain attribute, here it is a read-only property.
    return LLMRoute(
        small=cast(LLM, FallbackLLM(main, local_small, state, plain_cache, server)),
        large=cast(LLM, FallbackLLM(main, local_large, state, plain_cache, server)),
        cache=RoutedCache(settings.llm_cache_dir, state),
        state=state,
        primary_model=main.model,
        server=server,
    )


def add_route_notices(final: FinalReview, notices: list[str], out_dir: Path) -> FinalReview:
    """Add the notices to the review and to the `final.json` and `report.md` already on disk."""
    if not notices:
        return final
    updated = final.model_copy(update={"notices": [*final.notices, *notices]})
    (out_dir / "final.json").write_text(updated.model_dump_json(indent=2) + "\n", encoding="utf-8")
    report = out_dir / "report.md"
    text = report.read_text(encoding="utf-8")
    bullets = "".join(f"- {n}\n" for n in notices)
    head, sep, meta = text.rpartition("## Run Metadata")
    if final.notices:  # the section exists and ends just before the metadata
        head = head.rstrip("\n") + "\n" + bullets + "\n"
    else:
        head += "## Notices\n" + bullets + "\n"
    report.write_text(head + sep + meta, encoding="utf-8")
    return updated

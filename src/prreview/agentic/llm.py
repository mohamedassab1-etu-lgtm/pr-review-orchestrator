"""Model access for the agents: call limit, retry, and short prompts for the local model."""

from __future__ import annotations

from typing import Any, TypeVar, cast

from pydantic import BaseModel, ValidationError

from prreview.agentic.limits import LOCAL_PROMPT_CHARS, MAX_LLM_CALLS, REFUSED_WAIT_S
from prreview.agentic.pacing import PacingTransport
from prreview.config import Settings
from prreview.llm import LLM, LLMCache, LLMError, LLMResponse, OllamaLLM, call_json
from prreview.llm_providers.gemini import GeminiLLM
from prreview.llm_providers.local_server import LocalOllamaServer
from prreview.llm_providers.router import LLMRoute, build_route
from prreview.observability.budget import BudgetGuard

T = TypeVar("T", bound=BaseModel)

CUT_MARK = "\n[... older text removed to fit the local model ...]\n"


def shorten_middle(text: str, limit: int) -> str:
    """Keep the start (the task) and the end (the latest results); keep <untrusted> tags balanced."""
    if len(text) <= limit:
        return text
    head, tail = text[: limit // 3], text[-(limit - limit // 3) :]
    if head.count("<untrusted>") > head.count("</untrusted>"):
        head += "\n</untrusted>"
    first_close, first_open = tail.find("</untrusted>"), tail.find("<untrusted>")
    if first_close != -1 and (first_open == -1 or first_close < first_open):
        tail = "<untrusted>\n" + tail
    return head + CUT_MARK + tail


class ShortPromptLLM:
    """Local model with prompts cut to its small window (Ollama would drop the START silently)."""

    def __init__(self, inner: LLM, limit: int = LOCAL_PROMPT_CHARS) -> None:
        self._inner = inner
        self.model = inner.model
        self.params: dict[str, Any] = dict(getattr(inner, "params", {}))
        self._limit = limit

    def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        """Forward the call with a prompt that fits."""
        room = max(2_000, self._limit - len(system))
        return self._inner.chat(system, shorten_middle(user, room), json_schema=json_schema)


def local_agent_llm(settings: Settings, *, use_large: bool = False) -> LLM:
    """Local model alone, with prompts that fit its window."""
    return cast(LLM, ShortPromptLLM(cast(LLM, OllamaLLM.from_settings(settings, use_large=use_large))))


def build_agent_route(settings: Settings) -> LLMRoute | None:
    """Same Gemini-then-Qwen route as the default pipeline, with pacing and short local prompts."""
    pacing = PacingTransport(settings.llm_cache_dir / "gemini_call_times.json")
    return build_route(
        settings,
        primary=cast(
            LLM,
            GeminiLLM.from_settings(
                settings, transport=pacing, quota_wait_s=REFUSED_WAIT_S, wait_of=pacing.seconds_until_free
            ),
        ),
        fallback_small=local_agent_llm(settings),
        fallback_large=local_agent_llm(settings, use_large=True),
        server=LocalOllamaServer.from_settings(settings),
    )


class AgentLLM:
    """Counts the real calls of a review and refuses to go over the limit."""

    def __init__(self, inner: LLM, cache: LLMCache | None, budget: BudgetGuard) -> None:
        self._inner = inner
        self._cache = cache
        self.budget = budget
        self.calls = 0

    @property
    def model(self) -> str:
        """Current model: it changes when the route falls back to the local one."""
        return self._inner.model

    @property
    def params(self) -> dict[str, Any]:
        """Parameters of the current model (part of the cache key)."""
        return dict(getattr(self._inner, "params", {}))

    def chat(self, system: str, user: str, json_schema: dict[str, Any] | None = None) -> LLMResponse:
        """Forward one real call (cached answers never reach this method)."""
        if self.calls >= MAX_LLM_CALLS:
            raise LLMError(f"limit of {MAX_LLM_CALLS} LLM calls reached")
        self.calls += 1
        return self._inner.chat(system, user, json_schema=json_schema)

    def ask(self, system: str, user: str, schema: type[T]) -> T:
        """Return a validated answer.

        An answer in the wrong form gets one correction by the same model. `call_json` does its own retry
        after that, which is the signal for the route to let the local model answer.
        """
        llm = cast(LLM, self)
        try:
            return call_json(llm, system, user, schema, max_retries=0, cache=self._cache, budget=self.budget)
        except ValidationError as exc:
            problems = "; ".join(str(e["msg"]) for e in exc.errors()[:3])[:300]
        corrected = f"{user}\n\nYour last answer was refused: {problems}. Answer again in the right form."
        return call_json(llm, system, corrected, schema, max_retries=1, cache=self._cache, budget=self.budget)

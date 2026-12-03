"""Token and wall-clock budget guard (design invariant 5)."""

from __future__ import annotations

import time
from collections.abc import Callable


class BudgetExceeded(Exception):
    """Raised before an LLM call when token or wall-clock budget is exhausted."""

    def __init__(self, reason: str, used: float, limit: float) -> None:
        self.reason = reason
        self.used = used
        self.limit = limit
        super().__init__(f"Budget exceeded ({reason}): used={used}, limit={limit}")


class BudgetGuard:
    """Tracks token usage and elapsed wall-clock time for a single PR review run."""

    def __init__(
        self,
        max_tokens: int,
        max_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_tokens = max_tokens
        self.max_seconds = max_seconds
        self._clock = clock
        self._start = clock()
        self.tokens_in = 0
        self.tokens_out = 0

    @property
    def tokens_used(self) -> int:
        """Total tokens consumed so far (input + output)."""
        return self.tokens_in + self.tokens_out

    def elapsed_s(self) -> float:
        """Elapsed wall-clock seconds since guard creation."""
        return max(0.0, self._clock() - self._start)

    def exceeded_reason(self) -> str | None:
        """Return the exceeded budget reason without raising, or ``None`` if within budget."""
        if self.tokens_used >= self.max_tokens:
            return "token_budget"
        if self.elapsed_s() >= self.max_seconds:
            return "time_budget"
        return None

    def is_exceeded(self) -> bool:
        """Non-raising check indicating whether token or time budget has been reached."""
        return self.exceeded_reason() is not None

    def check_before_call(self) -> None:
        """Raise ``BudgetExceeded`` if no token or time budget remains for another call."""
        reason = self.exceeded_reason()
        if reason == "token_budget":
            raise BudgetExceeded(reason, used=float(self.tokens_used), limit=float(self.max_tokens))
        if reason == "time_budget":
            raise BudgetExceeded(reason, used=self.elapsed_s(), limit=float(self.max_seconds))

    def record_tokens(self, tokens_in: int, tokens_out: int) -> None:
        """Record token counts from a completed LLM call.

        Design note: recording never raises so an already-received LLM response can
        still be validated and returned; only the subsequent ``check_before_call()``
        blocks further calls (invariant 5 & 6).
        """
        self.tokens_in += max(0, tokens_in)
        self.tokens_out += max(0, tokens_out)

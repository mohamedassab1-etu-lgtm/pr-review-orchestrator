"""Keeps every request to Gemini under the free-tier limit per minute, for each API key.

`GeminiLLM` asks `seconds_until_free` first and takes a key with a free place, so the pause here is only
used when every usable key is full.

Design note: waiting a few seconds is better than being refused. A refusal (HTTP 429) is not repeated here:
`GeminiLLM` goes on with the next key. The pause sits at the HTTP level, because the client also repeats
"overloaded" requests by itself and Google counts them. Send times are kept in a small file, because two
reviews started one after the other are two processes sharing the same quota.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from prreview.agentic.limits import OVERLOADED_WAITS_S, REMOTE_CALLS_PER_MINUTE

logger = logging.getLogger(__name__)

WINDOW_S = 60.0


def _fingerprint(api_key: str) -> str:
    """Short hash of a key, so the file on disk never holds the key itself."""
    return hashlib.sha256(api_key.encode()).hexdigest()[:16]


class PacingTransport(httpx.BaseTransport):
    """HTTP transport that waits before a request when the current minute is full."""

    def __init__(
        self,
        state_file: Path,
        *,
        send: Callable[[httpx.Request], httpx.Response] | None = None,
        per_minute: int = REMOTE_CALLS_PER_MINUTE,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._file = state_file
        self._send = send or self._send_for_real
        self._per_minute = per_minute
        self._clock, self._sleep = clock, sleep
        self._http: httpx.HTTPTransport | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        """Wait for a free place and send. Overloaded requests are repeated after a pause."""
        key = _fingerprint(request.headers.get("x-goog-api-key", ""))
        self._wait_for_place(key)
        response = self._send(request)
        for pause in OVERLOADED_WAITS_S:
            if response.status_code != 503:
                break
            logger.warning("Gemini answered HTTP %d; retry in %.0f s", response.status_code, pause)
            response.close()
            self._sleep(pause)
            self._wait_for_place(key)
            response = self._send(request)
        return response

    def seconds_until_free(self, api_key: str) -> float:
        """Seconds before this key has a free place in its minute; 0 when it can be used now."""
        return self._pause_of(_fingerprint(api_key))

    def _pause_of(self, key: str) -> float:
        sent = self._recent().get(key, [])
        if len(sent) < self._per_minute:
            return 0.0
        return max(0.0, WINDOW_S - (self._clock() - sent[-self._per_minute]))

    def close(self) -> None:
        """Close the connection."""
        if self._http is not None:
            self._http.close()
            self._http = None

    def _send_for_real(self, request: httpx.Request) -> httpx.Response:
        if self._http is None:
            self._http = httpx.HTTPTransport()
        return self._http.handle_request(request)

    def _wait_for_place(self, key: str) -> None:
        pause = self._pause_of(key)
        if pause > 0:
            self._sleep(pause)
        times = self._recent()
        times[key] = [*times.get(key, []), self._clock()]
        try:
            self._file.parent.mkdir(parents=True, exist_ok=True)
            self._file.write_text(json.dumps(times), encoding="utf-8")
        except OSError as exc:  # pacing is a courtesy: never stop a review for it
            logger.warning("Cannot save the Gemini call times: %s", exc)

    def _recent(self) -> dict[str, list[float]]:
        """Send times of the last minute for each key (its fingerprint), all reviews included."""
        now = self._clock()
        try:
            saved = json.loads(self._file.read_text(encoding="utf-8"))
            recent = {k: sorted(float(t) for t in v if 0 <= now - t < WINDOW_S) for k, v in saved.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}
        return {k: v for k, v in recent.items() if v}

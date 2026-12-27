"""Several Gemini API keys: which one to use now, and when a stopped key may be used again.

How it works:
1. keys are tried in the order of `.env`; the first one that is not stopped, and that still has a free
   place in the current minute, is used. So the app rolls 1 -> 2 -> 3 -> 1 instead of waiting, and it waits
   only when every usable key is full;
2. when Google refuses a key, `read_refusal` reads why and `KeyBook` stores until when to leave it alone;
3. the next key takes over at once, inside the same request.

| Answer of Google            | The key is left alone                                  |
|-----------------------------|--------------------------------------------------------|
| 429, quota "per day"        | until the next midnight in California (Google's reset) |
| 429, quota "per minute"     | for the delay given by Google, else 60 seconds         |
| 400 / 401 / 403, wrong key  | for one hour, then it is tried again                   |

Overload (503) and network problems are not the fault of a key, so they never stop one.
Limits count per Google project: two keys of the same project share the same 500 requests.
The file on disk holds a fingerprint of each key, never the key itself.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx

logger = logging.getLogger(__name__)

GOOGLE_DAY = ZoneInfo("America/Los_Angeles")  # requests per day are counted in Pacific time
DEFAULT_PAUSE = timedelta(seconds=60)
REFUSED_PAUSE = timedelta(hours=1)
KEY_FILE = "gemini_keys.json"

Kind = Literal["daily_limit", "minute_limit", "refused"]
Clock = Callable[[], datetime]
WaitOf = Callable[[str], float]


def utc_now() -> datetime:
    """Current time; replaced in tests."""
    return datetime.now(tz=UTC)


@dataclass(frozen=True)
class Stop:
    """Why a key is stopped, and until when."""

    kind: Kind
    until: datetime

    def describe(self) -> str:
        """Short text in local time, for the terminal and the web page."""
        reason = {
            "daily_limit": "daily limit reached",
            "minute_limit": "limit per minute reached",
            "refused": "key refused by Google",
        }[self.kind]
        return f"{reason}, not used before {self.until.astimezone():%Y-%m-%d %H:%M:%S}"


def next_daily_reset(now: datetime) -> datetime:
    """Next midnight in California, summer time included."""
    tomorrow = now.astimezone(GOOGLE_DAY).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(), tzinfo=GOOGLE_DAY).astimezone(UTC)


def _error_details(response: httpx.Response) -> list[dict[str, Any]]:
    """Details of a Google error, or an empty list when the body has another form."""
    try:
        details = response.json()["error"]["details"]
    except (ValueError, KeyError, TypeError):
        return []
    return [d for d in details if isinstance(d, dict)] if isinstance(details, list) else []


def read_refusal(response: httpx.Response, now: datetime) -> Stop | None:
    """Tell whether this answer stops the key. `None` means the key itself is fine."""
    code = response.status_code
    if code in (401, 403) or (code == 400 and "API_KEY_INVALID" in response.text):
        return Stop("refused", now + REFUSED_PAUSE)
    if code != 429:
        return None
    pause = DEFAULT_PAUSE
    for detail in _error_details(response):
        for violation in detail.get("violations") or []:
            if isinstance(violation, dict) and "PerDay" in str(violation.get("quotaId")):
                return Stop("daily_limit", next_daily_reset(now))
        try:
            seconds = float(str(detail["retryDelay"]).removesuffix("s"))
        except (KeyError, ValueError):
            continue
        if 0 < seconds <= 3600:  # an odd value must not stop a key for days
            pause = timedelta(seconds=seconds + 1)
    return Stop("minute_limit", now + pause)


class KeyBook:
    """Remembers stopped keys, on disk when a path is given, so that the next review knows them too."""

    def __init__(self, path: Path | None = None, clock: Clock = utc_now) -> None:
        self._path = path
        self._memory: dict[str, Stop] = {}
        self.clock = clock

    def stop_of(self, key: str, model: str) -> Stop | None:
        """Current stop of a key, or `None` when it may be used. A past stop counts for nothing."""
        return self._read().get(self._name(key, model))

    def pick(self, keys: Sequence[str], model: str, wait_of: WaitOf | None = None) -> str | None:
        """Key to use now, or `None` when all are stopped.

        `wait_of` tells how many seconds a key needs before it has a free place in its minute. The shortest
        wait wins; at equal waits (usually zero) the order of `.env` decides.
        """
        stops = self._read()
        usable = [k for k in keys if self._name(k, model) not in stops]
        return min(usable, key=wait_of or (lambda _key: 0.0), default=None)

    def next_release(self, keys: Sequence[str], model: str) -> datetime | None:
        """Moment when the first stopped key comes back."""
        stops = self._read()
        return min((stops[n].until for k in keys if (n := self._name(k, model)) in stops), default=None)

    def stop(self, key: str, model: str, stop: Stop) -> None:
        """Leave a key alone until `stop.until`."""
        self._write({**self._read(), self._name(key, model): stop})

    def clear(self, key: str, model: str) -> None:
        """Forget the stop of a key that works again."""
        stops = self._read()
        if stops.pop(self._name(key, model), None) is not None:
            self._write(stops)

    @staticmethod
    def _name(key: str, model: str) -> str:
        """Fingerprint of a key. Limits are counted per model, so the model is part of the name."""
        return f"{hashlib.sha256(key.encode()).hexdigest()[:16]}:{model}"

    def _read(self) -> dict[str, Stop]:
        """Stops that are still valid. An unreadable file means "nothing known", never a crash."""
        stops = self._memory
        if self._path is not None:
            stops = {}
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                for name, item in raw.items():
                    stops[name] = Stop(item["kind"], datetime.fromisoformat(item["until"]))
            except FileNotFoundError:
                pass
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                logger.warning("Cannot read the state of the Gemini keys: %s", type(exc).__name__)
        now = self.clock()
        return {name: s for name, s in stops.items() if s.until.tzinfo is not None and s.until > now}

    def _write(self, stops: dict[str, Stop]) -> None:
        self._memory = stops
        if self._path is None:
            return
        data = {n: {"kind": s.kind, "until": s.until.astimezone(UTC).isoformat()} for n, s in stops.items()}
        temporary = self._path.with_name(f"{self._path.name}.{os.getpid()}.tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            temporary.replace(self._path)  # another review never sees a half-written file
        except OSError as exc:
            logger.warning("Cannot save the state of the Gemini keys: %s", exc)

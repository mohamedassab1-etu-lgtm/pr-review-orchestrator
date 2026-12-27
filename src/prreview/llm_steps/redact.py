"""Remove secrets from code before it reaches an LLM, a log or a report of the agents.

Design note: the first filter (`sanitize.redact_secrets`) misses common forms, for example
`AWS_SECRET_ACCESS_KEY = "..."` or a password inside a URL. This stricter one runs after it, for the code
window of the triage step and for everything the agents read or write. It prefers to hide too much: a
hidden harmless value costs nothing, a leaked key does. The report keeps the first filter, because this one
could hide a long file path. It recognises forms, so a secret that looks like an ordinary word can still pass.
"""

from __future__ import annotations

import re

from prreview.llm_steps.sanitize import redact_secrets as _first_filter

MARK = "[REDACTED]"

# Tokens that announce themselves with a fixed prefix.
_KNOWN_TOKEN = re.compile(
    r"\b(?:gh[pousr]_|github_pat_|glpat-|[sr]k_(?:live|test)_|sk-|xox[abeoprs]-|AIza|AQ\.|eyJ|hf_|pypi-)"
    r"[A-Za-z0-9_.\-]{12,}"
)
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9+/=._\-]{12,}")
_URL_PASSWORD = re.compile(r"(\b[a-z][a-z0-9+.\-]*://[^\s:/@'\"]*:)[^\s@'\"]+(@)", re.IGNORECASE)
# A quoted value given to a name that contains a secret word, wherever the word is in the name.
_NAMED_VALUE = re.compile(
    r"(?i)([a-z0-9_\-]*(?:secret|token|passw(?:or)?d|pwd|api_?-?key|access_?-?key|private_?-?key|credential)"
    r"[a-z0-9_\-]*\\?['\"]?\]?\s*(?::\s*[a-z_.]+\s*=|:|=)\s*[a-z]{0,2}\\?(['\"]))([^\r\n'\"\\]{6,})"
)
# A long run of random-looking characters: small and capital letters and digits together.
_RANDOM_RUN = re.compile(
    r"(?<![A-Za-z0-9+/_\-])(?=[A-Za-z0-9+/_\-]*[a-z])(?=[A-Za-z0-9+/_\-]*[A-Z])(?=[A-Za-z0-9+/_\-]*\d)"
    r"[A-Za-z0-9+/_\-]{32,}={0,2}"
)


def redact_secrets(text: str) -> str:
    """Replace the secrets we can recognise with `[REDACTED]`, keeping the names around them."""
    cleaned = _first_filter(text)
    cleaned = _KNOWN_TOKEN.sub(MARK, cleaned)
    cleaned = _BEARER.sub(lambda m: f"{m.group(1)} {MARK}", cleaned)
    cleaned = _URL_PASSWORD.sub(lambda m: f"{m.group(1)}{MARK}{m.group(2)}", cleaned)
    cleaned = _NAMED_VALUE.sub(lambda m: f"{m.group(1)}{MARK}", cleaned)
    return _RANDOM_RUN.sub(MARK, cleaned)

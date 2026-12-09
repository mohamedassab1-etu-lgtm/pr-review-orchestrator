"""Prompt sanitization, secret redaction, word capping, and deterministic templates."""

from __future__ import annotations

import re

from prreview.agents.security.secrets import (
    _AWS_KEY_RE,
    _ENV_LOOKUP_RE,
    _GENERIC_ASSIGN_RE,
    _PRIVATE_KEY_RE,
    MIN_SECRET_LENGTH,
    MIN_SHANNON_ENTROPY,
    _is_placeholder,
    shannon_entropy,
)
from prreview.schemas import Finding

# Bounded LLM step limits (invariant 5; target <= 8 LLM calls per PR overall).
MAX_EXPLAIN = 8
MAX_TRIAGE = 3
EXPLANATION_MAX_WORDS = 60
SUGGESTION_MAX_WORDS = 40
REASON_MAX_WORDS = 40
SNIPPET_WINDOW_LINES = 30
MAX_UNTRUSTED_CHARS = 4000
MAX_LLM_CALLS_PER_PR = 8

_UNTRUSTED_TAG_RE = re.compile(r"(?i)<\s*(/?)\s*untrusted\b[^>]*>|<\s*(/?)\s*untrusted")
_ZERO_WIDTH_OR_BIDI_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_RAW_URL_RE = re.compile(r"https?://\S+|ftp://\S+", re.IGNORECASE)


def _strip_unsafe_chars(text: str) -> str:
    no_ctrl = _CONTROL_CHAR_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    return _ZERO_WIDTH_OR_BIDI_RE.sub("", no_ctrl)


def wrap_untrusted(text: str, *, max_chars: int = MAX_UNTRUSTED_CHARS) -> str:
    """Sanitize untrusted repository/PR text and wrap it inside `<untrusted>` tags."""
    cleaned = _strip_unsafe_chars(text)
    neutralized = _UNTRUSTED_TAG_RE.sub(
        lambda m: m.group(0).replace("<", "&lt;").replace(">", "&gt;"),
        cleaned,
    )
    cap = max(1, max_chars)
    if len(neutralized) > cap:
        neutralized = neutralized[:cap].rstrip()
    return f"<untrusted>\n{neutralized}\n</untrusted>"


def cap_words(text: str, n: int) -> str:
    """Return `text` with whitespace normalized and truncated to at most `n` words."""
    if n <= 0:
        return ""
    words = text.split()
    return " ".join(words[:n])


def sanitize_output_prose(text: str, max_words: int) -> str:
    """Remove links, images, control chars, and cap LLM prose to `max_words`."""
    cleaned = _strip_unsafe_chars(text)
    cleaned = _MD_IMAGE_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _MD_LINK_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _RAW_URL_RE.sub("[link removed]", cleaned)
    cleaned = _UNTRUSTED_TAG_RE.sub("", cleaned)
    return cap_words(cleaned, max_words)


def _redact_line(line: str) -> str:
    redacted = _AWS_KEY_RE.sub("[REDACTED]", line)
    redacted = _PRIVATE_KEY_RE.sub("[REDACTED]", redacted)
    if _ENV_LOOKUP_RE.search(redacted):
        return redacted

    def _replace_generic(match: re.Match[str]) -> str:
        val = match.group(2)
        if len(val) < MIN_SECRET_LENGTH or _is_placeholder(val):
            return match.group(0)
        if shannon_entropy(val) < MIN_SHANNON_ENTROPY:
            return match.group(0)
        quote = match.group(1)
        start, end = match.span(2)
        prefix = match.group(0)[: start - match.start()]
        suffix = match.group(0)[end - match.start() :]
        return f"{prefix}[REDACTED]{suffix}" if suffix == quote else f"{prefix}[REDACTED]{quote}"

    return _GENERIC_ASSIGN_RE.sub(_replace_generic, redacted)


def redact_secrets(text: str) -> str:
    """Replace AWS keys, private-key headers, and high-entropy secrets with `[REDACTED]`."""
    return "\n".join(_redact_line(line) for line in text.splitlines())


def _safe_str(val: object, max_chars: int = 80) -> str:
    cleaned = _strip_unsafe_chars(str(val))
    cleaned = _MD_IMAGE_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _MD_LINK_RE.sub(lambda m: m.group(1), cleaned)
    cleaned = _RAW_URL_RE.sub("[link removed]", cleaned)
    return cleaned if len(cleaned) <= max_chars else cleaned[: max_chars - 3] + "..."


def template_explanation(finding: Finding) -> str:
    """Build a deterministic machine-fact explanation without an LLM (fallback & B1)."""
    data = finding.evidence[0].data if finding.evidence else {}
    cat = finding.category
    loc = finding.location.path

    if cat == "AR1_cycle":
        cycle_path = data.get("cycle_path") or data.get("cycle_nodes") or []
        chain = " -> ".join(_safe_str(n, 48) for n in cycle_path[:6])
        return cap_words(
            f"Introduced import cycle at {loc}: {chain}."
            if chain
            else f"Introduced a new dependency cycle involving {loc}.",
            EXPLANATION_MAX_WORDS,
        )
    if cat in ("AR2_layer_violation", "AR6_bypass"):
        src = _safe_str(data.get("source_layer", "?"))
        dst = _safe_str(data.get("target_layer", "?"))
        edge = data.get("edge") or []
        edge_txt = f" ({_safe_str(edge[0], 40)} -> {_safe_str(edge[1], 40)})" if len(edge) >= 2 else ""
        label = "Cross-boundary layer bypass" if cat == "AR6_bypass" else "Upward/forbidden layer import"
        return cap_words(f"{label} in {loc}{edge_txt}: layer {src} -> {dst}.", EXPLANATION_MAX_WORDS)
    if cat == "AR3_coupling":
        mod = _safe_str(data.get("module", loc))
        return cap_words(
            f"Coupling threshold exceeded in {mod} "
            f"(fan-in delta={data.get('fan_in_delta', 0)}, "
            f"fan-out delta={data.get('fan_out_delta', 0)}, "
            f"instability delta={data.get('instability_delta', 0)}).",
            EXPLANATION_MAX_WORDS,
        )
    if cat == "AR4_blast_radius":
        return cap_words(
            f"High blast radius on {loc}: {data.get('dependents_count', 0)}/"
            f"{data.get('total_modules', 0)} modules depend on changed code "
            f"(ratio={data.get('blast_ratio', 0)}).",
            EXPLANATION_MAX_WORDS,
        )
    if cat == "SEC_sast":
        rule_id = _safe_str(data.get("rule_id", "rule"))
        cwe = _safe_str(data.get("cwe", ""))
        cwe_txt = f" ({cwe})" if cwe else ""
        return cap_words(
            f"Semgrep rule {rule_id}{cwe_txt} matched at {loc}:{finding.location.start_line or 1}.",
            EXPLANATION_MAX_WORDS,
        )
    if cat == "SEC_secret":
        pat = _safe_str(data.get("pattern", "secret"))
        red = _safe_str(data.get("redacted", "****"))
        return cap_words(
            f"Hard-coded credential ({pat}, redacted={red}) "
            f"added at {loc}:{finding.location.start_line or 1}.",
            EXPLANATION_MAX_WORDS,
        )
    if cat == "DEBT_complexity":
        fn = _safe_str(data.get("function", loc))
        return cap_words(
            f"Complexity in {fn} at {loc} is {data.get('ccn_after', '?')} "
            f"(delta={data.get('delta_ccn', '?')}).",
            EXPLANATION_MAX_WORDS,
        )
    if cat == "DEBT_untested":
        changed_src = data.get("changed_source_files") or []
        return cap_words(
            f"{len(changed_src)} source file(s) modified without test file changes in this PR.",
            EXPLANATION_MAX_WORDS,
        )
    return cap_words(f"{finding.category} finding at {loc}.", EXPLANATION_MAX_WORDS)

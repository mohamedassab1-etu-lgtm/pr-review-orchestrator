"""Host-only FinalReview summary synthesizer with strict ID/link/sentence validation (Phase 4c)."""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from prreview.llm import LLM, LLMCache, LLMError, call_json
from prreview.llm_steps.explain import AccountingLLMProxy
from prreview.llm_steps.prompts import DEFENCE_BLOCK
from prreview.llm_steps.sanitize import sanitize_output_prose, wrap_untrusted
from prreview.observability.budget import BudgetExceeded, BudgetGuard
from prreview.schemas import Finding
from prreview.synthesis.scoring import Verdict

logger = logging.getLogger(__name__)

MAX_SYNTH_FINDINGS = 8
MAX_BEFORE_MERGING = 5
SUMMARY_MAX_WORDS = 120
BEFORE_ITEM_MAX_WORDS = 35
MIN_SUMMARY_SENTENCES = 3
MAX_SUMMARY_SENTENCES = 5

_FINDING_ID_RE = re.compile(r"\b([A-Z]+\d*_[a-z_]+:[0-9a-f]{16})\b")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

SYNTHESIZER_SYSTEM = (
    "You are a senior software architect writing the final pull-request review summary.\n"
    "The verdict and impact score have ALREADY been computed by deterministic code and are read-only facts.\n"
    'Output strict JSON matching: {"summary": str, "before_merging": [str, ...]}.\n'
    "Rules:\n"
    "- Write 'summary' as 3 to 5 concise sentences grounded strictly in the provided findings and metrics.\n"
    "- Provide at most 5 items in 'before_merging' (empty list if none needed).\n"
    "- Mention ONLY finding ids that appear in the input JSON; never invent findings or ids.\n"
    "- Do NOT change verdicts or severities, and do NOT include raw URLs or markdown links.\n"
    f"\n{DEFENCE_BLOCK}"
)


def count_sentences(text: str) -> int:
    """Count sentences using punctuation followed by whitespace/end so dotted modules stay 1 token."""
    cleaned = " ".join(text.split())
    if not cleaned:
        return 0
    parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(cleaned) if p.strip()]
    return len(parts)


class SynthesizerOutput(BaseModel):
    """Structured LLM summary schema for final review prose."""

    model_config = ConfigDict(extra="forbid")

    summary: str
    before_merging: list[str] = Field(default_factory=list, max_length=MAX_BEFORE_MERGING)


def _make_scoped_synth_schema(valid_ids: frozenset[str]) -> type[SynthesizerOutput]:
    """Create a schema subclass enforcing ID grounding, URL removal, and 3-5 sentence bounds."""

    class ScopedSynthesizerOutput(SynthesizerOutput):
        @model_validator(mode="after")
        def _validate_grounding_and_shape(self) -> ScopedSynthesizerOutput:
            # Strip links/URLs before checking sentence count & IDs so exfiltration tricks fail cleanly.
            clean_summary = sanitize_output_prose(self.summary, SUMMARY_MAX_WORDS)
            if (
                "https://" in self.summary.lower()
                or "http://" in self.summary.lower()
                or "](" in self.summary
            ):
                raise ValueError("URLs and markdown links are forbidden in summary")

            sent_count = count_sentences(clean_summary)
            if not (MIN_SUMMARY_SENTENCES <= sent_count <= MAX_SUMMARY_SENTENCES):
                raise ValueError(
                    f"summary must contain {MIN_SUMMARY_SENTENCES} to "
                    f"{MAX_SUMMARY_SENTENCES} sentences, got {sent_count}"
                )

            cleaned_items: list[str] = []
            for item in self.before_merging[:MAX_BEFORE_MERGING]:
                if "https://" in item.lower() or "http://" in item.lower() or "](" in item:
                    raise ValueError("URLs and markdown links are forbidden in before_merging")
                clean_item = sanitize_output_prose(item, BEFORE_ITEM_MAX_WORDS)
                if clean_item:
                    cleaned_items.append(clean_item)

            mentioned_ids = set(_FINDING_ID_RE.findall(clean_summary))
            for item in cleaned_items:
                mentioned_ids.update(_FINDING_ID_RE.findall(item))
            unknown = sorted(mentioned_ids - valid_ids)
            if unknown:
                raise ValueError(f"Unknown finding id(s) referenced: {', '.join(unknown)}")

            self.summary = clean_summary
            self.before_merging = cleaned_items
            return self

    return ScopedSynthesizerOutput


def template_summary(
    findings: Sequence[Finding],
    verdict: Verdict,
    impact: int,
) -> tuple[str, list[str]]:
    """Build deterministic 3-sentence review summary and action list without an LLM."""
    if not findings:
        return (
            f"Automated analysis completed with verdict {verdict} (impact score {impact}/100). "
            "No new architectural, technical-debt, or security regressions were detected on the PR delta. "
            "No blocking follow-up actions are required before merging.",
            [],
        )

    sev_counts = Counter(f.severity for f in findings)
    top_sev = ", ".join(
        f"{sev_counts[s]} {s}" for s in ("critical", "high", "medium", "low", "info") if sev_counts[s]
    )
    lead = findings[0]
    sent1 = (
        f"Automated analysis produced verdict {verdict} with an impact score of {impact}/100 across "
        f"{len(findings)} finding(s) ({top_sev})."
    )
    sent2 = (
        f"The highest-priority item is {lead.id} ({lead.category}, {lead.severity}) in {lead.location.path}."
    )
    sent3 = (
        "All findings remain backed by deterministic tool evidence and code-computed severities. "
        "Address high-severity items listed below before merging."
    )
    actions = [
        f"Resolve {f.id} ({f.category}, {f.severity}) in {f.location.path}"
        for f in findings[:MAX_BEFORE_MERGING]
        if f.severity in ("critical", "high", "medium")
    ]
    return f"{sent1} {sent2} {sent3}", actions


def _build_synth_user_prompt(
    findings: Sequence[Finding],
    *,
    verdict: Verdict,
    impact: int,
    analysts: dict[str, str],
) -> str:
    compact = [
        {
            "id": f.id,
            "category": f.category,
            "severity": f.severity,
            "path": wrap_untrusted(f.location.path, max_chars=200),
            "explanation": wrap_untrusted(f.explanation or f.title, max_chars=300),
        }
        for f in findings[:MAX_SYNTH_FINDINGS]
    ]
    sev_counts = Counter(f.severity for f in findings)
    payload: dict[str, Any] = {
        "verdict_read_only": verdict,
        "impact_score_read_only": impact,
        "total_findings": len(findings),
        "severity_counts": dict(sorted(sev_counts.items())),
        "analysts": dict(sorted(analysts.items())),
        "top_findings": compact,
    }
    return json.dumps(payload, sort_keys=True, indent=2)


def synthesize_summary(
    findings: Sequence[Finding],
    *,
    verdict: Verdict,
    impact: int,
    analysts: dict[str, str],
    llm: LLM | None,
    budget: BudgetGuard | None,
    cache: LLMCache | None,
    use_llm: bool,
) -> tuple[str, list[str], int, int, int, bool]:
    """Generate final summary + before-merging checklist, falling back deterministically on error.

    Returns ``(summary, before_merging, llm_calls, tokens_in, tokens_out, used_fallback)``.
    """
    if not findings or not use_llm or llm is None:
        summary, actions = template_summary(findings, verdict, impact)
        return summary, actions, 0, 0, 0, False

    if budget is not None and budget.is_exceeded():
        summary, actions = template_summary(findings, verdict, impact)
        return summary, actions, 0, 0, 0, True

    top_findings = list(findings[:MAX_SYNTH_FINDINGS])
    valid_ids = frozenset(f.id for f in top_findings)
    schema = _make_scoped_synth_schema(valid_ids)
    user_prompt = _build_synth_user_prompt(
        top_findings,
        verdict=verdict,
        impact=impact,
        analysts=analysts,
    )

    proxy = AccountingLLMProxy(llm)
    active_budget = budget if budget is not None else BudgetGuard(max_tokens=10_000_000, max_seconds=3600.0)
    in_before = active_budget.tokens_in
    out_before = active_budget.tokens_out

    try:
        parsed = call_json(
            proxy,
            SYNTHESIZER_SYSTEM,
            user_prompt,
            schema,
            max_retries=1,
            cache=cache,
            budget=active_budget,
        )
        return (
            parsed.summary,
            parsed.before_merging,
            proxy.calls_made,
            active_budget.tokens_in - in_before,
            active_budget.tokens_out - out_before,
            False,
        )
    except (LLMError, BudgetExceeded, ValidationError) as exc:
        logger.warning("Synthesizer falling back to template summary: %s", exc)
        summary, actions = template_summary(findings, verdict, impact)
        return (
            summary,
            actions,
            proxy.calls_made,
            active_budget.tokens_in - in_before,
            active_budget.tokens_out - out_before,
            True,
        )

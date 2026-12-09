"""Host-only LLM dependency finding explainer with strict ID validation (3b-2)."""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from prreview.llm import LLM, LLMCache, LLMError, LLMResponse, call_json
from prreview.llm_steps.prompts import DEPENDENCY_EXPLAINER_SYSTEM
from prreview.llm_steps.sanitize import (
    EXPLANATION_MAX_WORDS,
    MAX_EXPLAIN,
    SUGGESTION_MAX_WORDS,
    redact_secrets,
    sanitize_output_prose,
    template_explanation,
    wrap_untrusted,
)
from prreview.observability.budget import BudgetExceeded, BudgetGuard
from prreview.schemas import AgentReport, Finding, Severity

logger = logging.getLogger(__name__)

_SEVERITY_ORDER: dict[Severity, int] = {
    "critical": 0,
    "high": 1,
    "medium": 2,
    "low": 3,
    "info": 4,
}


class DependencyExplainItem(BaseModel):
    """Single validated explanation entry returned by the dependency explainer LLM."""

    model_config = ConfigDict(extra="forbid")

    id: str
    explanation: str
    suggestion: str | None = ""


class DependencyExplainResponse(BaseModel):
    """Closed output schema for `explain_dependency_findings` (no severity or intent fields)."""

    model_config = ConfigDict(extra="forbid")

    items: list[DependencyExplainItem] = Field(default_factory=list)


class AccountingLLMProxy:
    """Thin proxy forwarding `chat` calls while counting actual non-cached LLM invocations."""

    def __init__(self, inner: LLM) -> None:
        self._inner = inner
        self.model: str = inner.model
        raw_params = getattr(inner, "params", {})
        self.params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, dict) else {}
        self.calls_made = 0

    def chat(
        self,
        system: str,
        user: str,
        json_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Invoke wrapped LLM client and increment non-cached call counter."""
        self.calls_made += 1
        return self._inner.chat(system, user, json_schema=json_schema)


def _sanitize_fact_value(value: Any) -> Any:
    """Wrap any untrusted string names/paths inside evidence facts with `<untrusted>`."""
    if isinstance(value, str):
        return wrap_untrusted(redact_secrets(value), max_chars=240)
    if isinstance(value, (list, tuple)):
        return [_sanitize_fact_value(v) for v in value[:12]]
    if isinstance(value, dict):
        return {str(k): _sanitize_fact_value(v) for k, v in sorted(value.items())}
    return value


def _build_explainer_payload(candidates: list[Finding]) -> str:
    items_payload: list[dict[str, Any]] = []
    for f in candidates:
        raw_facts = f.evidence[0].data if f.evidence else {}
        items_payload.append(
            {
                "id": f.id,
                "category": f.category,
                "severity": f.severity,
                "path": wrap_untrusted(redact_secrets(f.location.path), max_chars=200),
                "facts": _sanitize_fact_value(raw_facts),
            }
        )
    return json.dumps({"findings": items_payload}, sort_keys=True, indent=2)


def _apply_template_fallback(report: AgentReport, findings: list[Finding]) -> list[Finding]:
    return [f.model_copy(update={"explanation": template_explanation(f)}) for f in findings]


def explain_dependency_findings(
    report: AgentReport,
    llm: LLM,
    budget: BudgetGuard | None = None,
    cache: LLMCache | None = None,
) -> AgentReport:
    """Add prose explanations and suggestions to top dependency findings without mutating `report`.

    Never sends PR title or description, never alters severities/categories/IDs, and
    gracefully falls back to deterministic ``template_explanation`` on any LLM/budget error.
    """
    if not report.findings:
        return report.model_copy(deep=True)

    prioritized = sorted(
        report.findings,
        key=lambda f: (_SEVERITY_ORDER[f.severity], f.location.path, f.location.start_line or 0, f.id),
    )
    selected = prioritized[:MAX_EXPLAIN]
    selected_ids = {f.id for f in selected}
    user_prompt = _build_explainer_payload(selected)

    proxy = AccountingLLMProxy(llm)
    active_budget = budget if budget is not None else BudgetGuard(max_tokens=10_000_000, max_seconds=3600.0)
    in_before = active_budget.tokens_in
    out_before = active_budget.tokens_out

    try:
        parsed = call_json(
            proxy,
            DEPENDENCY_EXPLAINER_SYSTEM,
            user_prompt,
            DependencyExplainResponse,
            max_retries=1,
            cache=cache,
            budget=active_budget,
        )
        fallback_used = False
    except (LLMError, BudgetExceeded, ValidationError) as exc:
        logger.warning("Dependency explainer falling back to templates: %s", exc)
        parsed = None
        fallback_used = True

    tokens_in_delta = active_budget.tokens_in - in_before
    tokens_out_delta = active_budget.tokens_out - out_before

    if fallback_used or parsed is None:
        updated_findings = _apply_template_fallback(report, list(report.findings))
    else:
        by_id: dict[str, DependencyExplainItem] = {}
        for item in parsed.items:
            if item.id not in selected_ids or item.id in by_id:
                continue
            by_id[item.id] = item

        updated_findings = []
        for f in report.findings:
            if f.id not in selected_ids:
                updated_findings.append(f.model_copy(update={"explanation": template_explanation(f)}))
                continue
            matched = by_id.get(f.id)
            if matched is None:
                updated_findings.append(f.model_copy(update={"explanation": template_explanation(f)}))
                continue
            clean_exp = sanitize_output_prose(matched.explanation, EXPLANATION_MAX_WORDS)
            if not clean_exp:
                clean_exp = template_explanation(f)
            clean_sug = sanitize_output_prose(matched.suggestion or "", SUGGESTION_MAX_WORDS) or None
            updated_findings.append(f.model_copy(update={"explanation": clean_exp, "suggestion": clean_sug}))

    new_metrics = {
        **report.metrics,
        "llm_calls": float(proxy.calls_made),
        "llm_tokens_in": float(tokens_in_delta),
        "llm_tokens_out": float(tokens_out_delta),
        "llm_fallback": 1.0 if fallback_used else 0.0,
    }
    return report.model_copy(
        update={
            "findings": updated_findings,
            "metrics": dict(sorted(new_metrics.items())),
            "tokens_in": report.tokens_in + tokens_in_delta,
            "tokens_out": report.tokens_out + tokens_out_delta,
        }
    )

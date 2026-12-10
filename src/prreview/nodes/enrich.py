"""Host-side sequential `enrich` node running dependency explainer and security triage."""

from __future__ import annotations

from typing import Any

from prreview.llm import LLM, LLMCache
from prreview.llm_steps.explain import explain_dependency_findings
from prreview.llm_steps.sanitize import template_explanation
from prreview.llm_steps.triage import triage_security_findings
from prreview.observability.budget import BudgetGuard
from prreview.schemas import AgentReport, ReviewState

BUDGET_REACHED_NOTICE = "LLM budget reached; remaining steps fell back to deterministic output."


def _fill_template_explanations(report: AgentReport) -> AgentReport:
    if not report.findings:
        return report.model_copy(deep=True)
    updated = [f.model_copy(update={"explanation": template_explanation(f)}) for f in report.findings]
    return report.model_copy(update={"findings": updated})


def enrich_reports(
    reports: list[AgentReport],
    state: ReviewState,
    *,
    llm: LLM,
    budget: BudgetGuard,
    cache: LLMCache | None,
    use_llm: bool,
    explain: bool,
    triage: bool,
) -> dict[str, Any]:
    """Enrich dependency and security findings on the host under a shared budget and cache."""
    pr = state["pr"]
    notices = list(state.get("notices", []))
    total_calls = int(state.get("llm_calls", 0))
    total_in = int(state.get("tokens_in", 0))
    total_out = int(state.get("tokens_out", 0))
    budget_noticed = False

    has_dep = any(r.agent == "dependency" and bool(r.findings) for r in reports)
    has_sast = any(
        r.agent == "security" and any(f.category == "SEC_sast" for f in r.findings) for r in reports
    )
    has_work = use_llm and ((explain and has_dep) or (triage and has_sast))

    if has_work and budget.is_exceeded():
        notices.append(BUDGET_REACHED_NOTICE)
        budget_noticed = True

    updated_reports: list[AgentReport] = []
    for report in sorted(reports, key=lambda r: r.agent):
        if report.agent == "dependency" and report.findings:
            if use_llm and explain and not budget.is_exceeded():
                out = explain_dependency_findings(report, llm, budget=budget, cache=cache)
                total_calls += int(out.metrics.get("llm_calls", 0.0))
                total_in += int(out.metrics.get("llm_tokens_in", 0.0))
                total_out += int(out.metrics.get("llm_tokens_out", 0.0))
                if out.metrics.get("llm_fallback") == 1.0 and budget.is_exceeded() and not budget_noticed:
                    notices.append(BUDGET_REACHED_NOTICE)
                    budget_noticed = True
                updated_reports.append(out)
            else:
                if use_llm and explain and budget.is_exceeded() and not budget_noticed:
                    notices.append(BUDGET_REACHED_NOTICE)
                    budget_noticed = True
                updated_reports.append(_fill_template_explanations(report))
        elif report.agent == "security" and any(f.category == "SEC_sast" for f in report.findings):
            if use_llm and triage and not budget.is_exceeded():
                out = triage_security_findings(report, pr, llm, budget=budget, cache=cache)
                total_calls += int(out.metrics.get("llm_calls", 0.0))
                total_in += int(out.metrics.get("llm_tokens_in", 0.0))
                total_out += int(out.metrics.get("llm_tokens_out", 0.0))
                if out.metrics.get("llm_fallback") == 1.0 and budget.is_exceeded() and not budget_noticed:
                    notices.append(BUDGET_REACHED_NOTICE)
                    budget_noticed = True
                downgraded_desc: list[str] = []
                for orig, triaged in zip(report.findings, out.findings, strict=False):
                    if orig.id == triaged.id and triaged.severity != orig.severity:
                        downgraded_desc.append(f"{triaged.id} (was {orig.severity})")
                if downgraded_desc:
                    notices.append(
                        f"LLM triage downgraded {len(downgraded_desc)} finding(s): "
                        + ", ".join(downgraded_desc)
                    )
                updated_reports.append(out)
            else:
                if use_llm and triage and budget.is_exceeded() and not budget_noticed:
                    notices.append(BUDGET_REACHED_NOTICE)
                    budget_noticed = True
                updated_reports.append(_fill_template_explanations(report))
        elif not use_llm and report.findings:
            updated_reports.append(_fill_template_explanations(report))
        else:
            updated_reports.append(report.model_copy(deep=True))

    return {
        "enriched_reports": updated_reports,
        "notices": notices,
        "llm_calls": total_calls,
        "tokens_in": total_in,
        "tokens_out": total_out,
    }

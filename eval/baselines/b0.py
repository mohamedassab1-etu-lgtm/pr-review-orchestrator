"""Baseline B0: single-shot zero-shot LLM review over raw unified git diff (Phase 6f)."""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from prreview.config import Settings, load_settings
from prreview.llm import LLM, LLMCache, LLMError, OllamaLLM, call_json
from prreview.llm_steps.explain import AccountingLLMProxy
from prreview.llm_steps.prompts import DEFENCE_BLOCK
from prreview.llm_steps.sanitize import cap_words, wrap_untrusted
from prreview.observability.budget import BudgetExceeded, BudgetGuard
from prreview.schemas import AgentName, Evidence, FinalReview, Finding, Location, make_finding_id
from prreview.synthesis.merge import merge_and_rank_findings
from prreview.synthesis.scoring import score_and_verdict
from prreview.synthesis.synthesizer import template_summary

logger = logging.getLogger(__name__)

MAX_DIFF_CHARS = 6000
MAX_B0_FINDINGS = 5

B0Category = Literal[
    "AR1_cycle",
    "AR2_layer_violation",
    "AR3_coupling",
    "AR6_bypass",
    "SEC_sast",
    "SEC_secret",
]
B0Severity = Literal["info", "low", "medium", "high"]

B0_SYSTEM_PROMPT = (
    "You are performing a zero-shot code review given ONLY a unified git diff.\n"
    "Identify architectural regressions (AR1_cycle, AR2_layer_violation, AR3_coupling, AR6_bypass) "
    "or security issues (SEC_sast, SEC_secret) introduced by the diff.\n"
    'Output strict JSON matching: {"findings": [{"category": ..., "file": ..., "severity": ..., '
    '"confidence": 0.0..1.0, "reason": ...}]}.\n'
    f"Return at most {MAX_B0_FINDINGS} findings; cite exact file paths from the diff headers.\n"
    f"\n{DEFENCE_BLOCK}"
)


class B0RawFinding(BaseModel):
    """Single closed-schema candidate returned by B0 zero-shot diff prompt."""

    model_config = ConfigDict(extra="forbid")

    category: B0Category
    file: str
    severity: B0Severity
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class B0Output(BaseModel):
    """Closed wrapper schema for B0 LLM JSON output."""

    model_config = ConfigDict(extra="forbid")

    findings: list[B0RawFinding] = Field(default_factory=list, max_length=MAX_B0_FINDINGS)


def _norm_rel(path: str) -> str:
    cleaned = path.replace("\\", "/").strip()
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if cleaned.startswith("a/") or cleaned.startswith("b/"):
        cleaned = cleaned[2:]
    return cleaned


def _git_unified_diff(
    repo_dir: str | Path, base_sha: str, head_sha: str, *, timeout_s: int = 30
) -> tuple[str, set[str]]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"}
    diff_proc = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--no-ext-diff", "--no-textconv", base_sha, head_sha],
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        timeout=timeout_s,
        check=False,
    )
    if diff_proc.returncode != 0:
        raise RuntimeError(f"git diff failed in {repo_dir}: {diff_proc.stderr.strip()}")

    names_proc = subprocess.run(
        ["git", "-C", str(repo_dir), "diff", "--name-only", base_sha, head_sha],
        env=env,
        capture_output=True,
        text=True,
        shell=False,
        timeout=timeout_s,
        check=False,
    )
    if names_proc.returncode != 0:
        raise RuntimeError(f"git diff --name-only failed in {repo_dir}: {names_proc.stderr.strip()}")

    changed_paths = {_norm_rel(ln) for ln in names_proc.stdout.splitlines() if ln.strip()}
    return diff_proc.stdout, changed_paths


def truncate_diff(raw_diff: str, max_chars: int = MAX_DIFF_CHARS) -> tuple[str, bool]:
    """Cap unified diff at ``max_chars`` and append an explicit truncation notice if cut."""
    if len(raw_diff) <= max_chars:
        return raw_diff, False
    marker = f"\n...[truncated at {max_chars} chars]"
    keep = max(0, max_chars - len(marker))
    return raw_diff[:keep] + marker, True


def convert_b0_findings(raw_items: list[B0RawFinding], diff_files: set[str]) -> tuple[list[Finding], int]:
    """Convert raw LLM items to validated ``Finding``s, dropping files absent from the diff."""
    converted: list[Finding] = []
    dropped_outside = 0
    for item in raw_items:
        norm_file = _norm_rel(item.file)
        if not norm_file or norm_file not in diff_files:
            dropped_outside += 1
            continue
        agent: AgentName = "security" if item.category.startswith("SEC_") else "dependency"
        loc = Location(path=norm_file)
        ev_hash = hashlib.sha256(item.reason.encode("utf-8")).hexdigest()[:12]
        reason_capped = cap_words(item.reason, 40)
        ev = [
            Evidence(
                tool="llm",
                kind="llm_claim",
                data={"file": norm_file, "reason": reason_capped, "claim_sha256": ev_hash},
            )
        ]
        fid = make_finding_id(item.category, loc, ev)
        converted.append(
            Finding(
                id=fid,
                agent=agent,
                category=item.category,
                title=f"Zero-shot B0 claim: {item.category} in {norm_file}",
                severity=item.severity,
                confidence=round(float(item.confidence), 4),
                location=loc,
                evidence=ev,
                explanation=reason_capped,
                introduced_by_pr=True,
            )
        )
    return converted, dropped_outside


def run_b0_review(
    repo_dir: str | Path,
    base_sha: str,
    head_sha: str,
    *,
    settings: Settings | None = None,
    llm: LLM | None = None,
    cache: LLMCache | None = None,
    out_dir: Path | None = None,
) -> FinalReview:
    """Run B0 zero-shot diff baseline and compute merge/scoring/verdict identically to B1/B3."""
    started = time.perf_counter()
    cfg = settings or load_settings(env_file=None)
    active_llm = (
        llm
        if llm is not None
        else OllamaLLM(
            base_url=cfg.llm_base_url,
            model=cfg.llm_model_small,
            temperature=0.0,
            num_ctx=cfg.llm_num_ctx,
            timeout_s=float(cfg.llm_timeout_s),
        )
    )
    active_cache = cache if cache is not None else LLMCache(cfg.llm_cache_dir)
    budget = BudgetGuard(cfg.max_tokens_per_pr, float(cfg.run_timeout_s))

    raw_diff, diff_files = _git_unified_diff(repo_dir, base_sha, head_sha, timeout_s=cfg.tool_timeout_s)
    capped_diff, was_truncated = truncate_diff(raw_diff, MAX_DIFF_CHARS)
    wrapped = wrap_untrusted(capped_diff, max_chars=MAX_DIFF_CHARS + 200)
    user_prompt = f"Unified diff (changed files: {', '.join(sorted(diff_files))}):\n{wrapped}"

    notices: list[str] = []
    if was_truncated:
        notices.append(f"B0 diff truncated at {MAX_DIFF_CHARS} characters.")

    proxy = AccountingLLMProxy(active_llm)
    raw_findings: list[B0RawFinding] = []
    try:
        parsed = call_json(
            proxy,
            B0_SYSTEM_PROMPT,
            user_prompt,
            B0Output,
            max_retries=1,
            cache=active_cache,
            budget=budget,
        )
        raw_findings = parsed.findings
    except (LLMError, BudgetExceeded, ValidationError) as exc:
        logger.warning("B0 call failed; returning empty findings: %s", exc)
        notices.append(f"B0 LLM fallback ({type(exc).__name__}): {exc}")

    findings, dropped_outside = convert_b0_findings(raw_findings, diff_files)
    if dropped_outside:
        notices.append(f"B0 dropped {dropped_outside} finding(s) whose file was not in the diff.")

    merged = merge_and_rank_findings(findings)
    impact, verdict = score_and_verdict(merged)
    summary, _actions = template_summary(merged, verdict, impact)
    elapsed_s = round(time.perf_counter() - started, 4)

    final = FinalReview(
        verdict=verdict,
        impact_score=impact,
        summary=summary,
        findings=merged,
        analysts={"b0_llm": "ok" if not notices or "LLM fallback" not in " ".join(notices) else "failed"},
        cost={
            "tokens_in": float(budget.tokens_in),
            "tokens_out": float(budget.tokens_out),
            "llm_calls": float(proxy.calls_made),
            "verified_confirmed": 0.0,
            "verified_downgraded": 0.0,
            "verified_dropped": 0.0,
            "seconds": elapsed_s,
            "usd": 0.0,
        },
        notices=notices,
    )
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "final.json").write_text(final.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return final

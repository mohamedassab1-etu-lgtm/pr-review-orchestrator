"""Do the agents give the same answer when the same pull request is reviewed again?

Usage: python -m eval.stability_agents

12 pull requests, 5 reviews each, answers never taken from the cache, Gemini only. The choice is written here
before the first review: on DEV, the first example of six kinds; among the new problems, the first of four
groups; two demonstration scenarios. TEST is not used.
The analyser output is computed once per pull request, so every difference comes from the model.
An interrupted run continues where it stopped (`reports/eval/stability/results.jsonl`).
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eval.compare_agents_dev import MANIFEST, ROOT, SharedAnalysts, gemini_only, load_rows, model_was_missing
from eval.compare_extra import build, host_copies
from eval.extra_problems_new import NEW_PROBLEMS
from eval.metrics import jaccard_stability
from eval.oracle import InjectionManifest
from prreview.agentic.graph import run_agentic_review
from prreview.config import Settings, load_settings
from prreview.demo.scenarios import build_demo_repo
from prreview.graph import ReviewOptions
from prreview.llm import LLM

RUNS = 5
RUN_DIR = ROOT / "reports/eval/stability"
SUMMARY = ROOT / "eval/results/agents/stability"
DEV_KINDS = ("AR1_cycle", "AR2_layer_violation", "AR3_coupling", "AR6_bypass", "SEC_sast", "gold_pr")
NEW_GROUPS = ("api", "dependency", "god_module", "risky_call")
SCENARIOS = ("mixed", "hostile-comment")


@dataclass(frozen=True)
class Case:
    """One pull request to review several times."""

    name: str
    source: str
    repo: Path
    base: str
    head: str
    config: Path | None


def choose_cases(settings: Settings) -> list[Case]:
    """The 12 pull requests, always the same."""
    manifest = InjectionManifest.model_validate_json(MANIFEST.read_bytes())
    cases = []
    for kind in DEV_KINDS:
        ex = next(e for e in manifest.examples if e.split == "dev" and e.kind == kind)
        config = ROOT / ex.arch_config if ex.arch_config else None
        cases.append(Case(ex.id, "dev", ROOT / ex.repo_dir, ex.base_sha, ex.head_sha, config))
    hosts = host_copies()
    for group in NEW_GROUPS:
        problem = next(p for p in NEW_PROBLEMS if p.group == group)
        repo, base, arch = hosts[problem.host]
        head = build(problem, repo, base)
        cases.append(Case(problem.id, "new", repo, base, head, ROOT / arch if arch else None))
    demo = build_demo_repo(settings.prreview_workdir, ROOT)
    for name in SCENARIOS:
        head = demo.branches[f"demo/{name}"]
        cases.append(Case(name, "demo", demo.repo_path, demo.main_sha, head, None))
    return cases


def review_once(
    case: Case, run: int, analysts: SharedAnalysts, settings: Settings, llm: LLM
) -> dict[str, Any]:
    """One review without the cache."""
    out = RUN_DIR / "examples" / case.name / str(run)
    options = ReviewOptions(
        sandbox_mode="none",
        config_path=case.config,
        out_dir=out,
        cleanup=True,
        workdir=(RUN_DIR / "workdir").resolve(),
    )
    started = time.perf_counter()
    final = run_agentic_review(
        case.repo,
        case.base,
        case.head,
        options,
        settings=settings,
        llm=llm,
        cache=None,
        agent_runner=analysts,
    )
    return {
        "example_id": f"{case.name}#{run}",
        "final": final.model_dump(mode="json"),
        "agent_log": json.loads((out / "agents.json").read_text(encoding="utf-8")),
        "seconds": round(time.perf_counter() - started, 1),
    }


def describe(case: Case, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """How much the reviews of one pull request differ."""
    finals = [row["final"] for row in rows]
    verdicts = Counter(f["verdict"] for f in finals)
    scores = [f["impact_score"] for f in finals]
    ids = [{f["id"] for f in final["findings"]} for final in finals]
    severities = {tuple(sorted((f["id"], f["severity"]) for f in final["findings"])) for final in finals}
    return {
        "id": case.name,
        "source": case.source,
        "runs": len(rows),
        "verdicts": dict(verdicts),
        "same_verdict": len(verdicts) == 1,
        "scores": scores,
        "score_range": max(scores) - min(scores),
        "jaccard": jaccard_stability([[one] for one in ids]),
        "same_findings_and_severities": len(severities) == 1,
        "remarks": [sum(r["status"] == "not_confirmed" for r in row["agent_log"]["remarks"]) for row in rows],
        "seconds": [row["seconds"] for row in rows],
    }


def summarise(cases: list[dict[str, Any]]) -> dict[str, Any]:
    """The figures quoted in the report."""
    majority = sum(max(c["verdicts"].values()) for c in cases)
    return {
        "pull_requests": len(cases),
        "runs_each": RUNS,
        "same_verdict_every_time": sum(c["same_verdict"] for c in cases),
        "reviews_with_the_majority_verdict": [majority, sum(c["runs"] for c in cases)],
        "same_findings_and_severities": sum(c["same_findings_and_severities"] for c in cases),
        "mean_jaccard": round(statistics.fmean(c["jaccard"] for c in cases), 3),
        "largest_score_range": max(c["score_range"] for c in cases),
        "median_seconds": round(statistics.median(s for c in cases for s in c["seconds"]), 1),
        "cases": cases,
    }


def to_markdown(summary: dict[str, Any]) -> str:
    """Short table for people."""
    good, total = summary["reviews_with_the_majority_verdict"]
    lines = [
        f"# Stability of the agents ({summary['pull_requests']} pull requests, {RUNS} reviews each)",
        "",
        "Gemini only, no cached answer, same analyser output for the five reviews.",
        "",
        f"- Same verdict five times: {summary['same_verdict_every_time']} of {summary['pull_requests']}.",
        f"- Reviews that give the most frequent verdict: {good} of {total}.",
        f"- Same findings and severities five times: {summary['same_findings_and_severities']}.",
        f"- Mean Jaccard similarity of the finding lists: {summary['mean_jaccard']}.",
        f"- Largest difference of impact score: {summary['largest_score_range']} points.",
        "",
        "| Pull request | Verdicts | Impact scores | Jaccard | Remarks not proven |",
        "|---|---|---|---|---|",
    ]
    for c in summary["cases"]:
        verdicts = ", ".join(f"{name} x{n}" for name, n in c["verdicts"].items())
        lines.append(f"| {c['id']} | {verdicts} | {c['scores']} | {c['jaccard']} | {c['remarks']} |")
    return "\n".join(lines) + "\n"


def main() -> int:
    """Run the missing reviews, then write the summary."""
    settings = load_settings()
    cases = choose_cases(settings)
    llm = gemini_only(settings)
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    results = RUN_DIR / "results.jsonl"
    rows = load_rows(results)
    for case in cases:
        analysts = SharedAnalysts()
        for run in range(1, RUNS + 1):
            if f"{case.name}#{run}" in rows:
                continue
            row = review_once(case, run, analysts, settings, llm)
            if model_was_missing(row["agent_log"]):
                print(f"STOP at {row['example_id']}: {row['agent_log']['problems']}", file=sys.stderr)
                return 1
            rows[row["example_id"]] = row
            with results.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        print(case.name, "done", file=sys.stderr, flush=True)
    described = [describe(c, [rows[f"{c.name}#{n}"] for n in range(1, RUNS + 1)]) for c in cases]
    summary = summarise(described)
    SUMMARY.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    SUMMARY.with_suffix(".md").write_text(to_markdown(summary), encoding="utf-8")
    print(to_markdown(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

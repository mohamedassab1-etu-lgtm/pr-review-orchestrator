"""Compare agent mode with the default rules on the DEV examples (never TEST).

Both modes review the same pull request, on the same analyser output, so the only difference is what the
agents decided. The split is written in the code on purpose: no option can point this script at TEST.

Usage: python -m eval.compare_agents_dev [--limit N]
Interrupted runs continue where they stopped (one line per example in `reports/eval/agents_dev/`).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

from eval.metrics import ExampleResult, compute_paired_comparison, evaluate_run_summary
from eval.oracle import InjectionManifest, ManifestExample
from prreview.agentic.graph import run_agentic_review
from prreview.agentic.limits import REFUSED_WAIT_S
from prreview.agentic.pacing import PacingTransport
from prreview.config import Settings, load_settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import LLM, LLMCache
from prreview.llm_providers.gemini import GeminiLLM
from prreview.sandbox import run_agent_sandboxed
from prreview.schemas import AgentReport, PRContext

SPLIT = "dev"
ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "eval/datasets/injection_manifest.json"
RUN_DIR = ROOT / "reports/eval/agents_dev"
SUMMARY = ROOT / "eval/results/agents/agents_dev"  # own folder: the web page lists eval/results/*.json
MODES = ("rules", "agents")


def gemini_only(settings: Settings) -> LLM:
    """The remote model alone: a comparison must not mix two models, and loading Qwen can crash WSL."""
    pacing = PacingTransport(settings.llm_cache_dir / "gemini_call_times.json")
    return cast(
        LLM,
        GeminiLLM.from_settings(
            settings, transport=pacing, quota_wait_s=REFUSED_WAIT_S, wait_of=pacing.seconds_until_free
        ),
    )


def model_was_missing(log: dict[str, Any]) -> bool:
    """True when the agents stopped for lack of a model or time: such a review must not be counted."""
    return log["status"] == "failed" or any("wrong form" not in p for p in log["problems"])


class SharedAnalysts:
    """Runs each analyst once per pull request; both modes read the same report."""

    def __init__(self) -> None:
        self._reports: dict[tuple[str, str], AgentReport] = {}

    def __call__(self, agent: Any, pr: PRContext, config: Path | None, settings: Settings) -> AgentReport:
        key = (str(agent), pr.head_sha)
        if key not in self._reports:
            self._reports[key] = run_agent_sandboxed(agent, pr, config_path=config, settings=settings)
        return self._reports[key].model_copy(deep=True)


def review_both(ex: ManifestExample, settings: Settings) -> dict[str, Any]:
    """Review one example with the default rules (no LLM), then with the agents."""
    analysts = SharedAnalysts()
    out = RUN_DIR / "examples" / ex.id
    row: dict[str, Any] = {"example_id": ex.id}
    for mode in MODES:
        started = time.perf_counter()
        options = ReviewOptions(
            use_llm=mode == "agents",
            sandbox_mode="none",
            config_path=Path(ex.arch_config) if ex.arch_config else None,
            out_dir=out / mode,
            cleanup=True,
            workdir=(RUN_DIR / "workdir").resolve(),
        )
        if mode == "rules":
            final = run_review(
                ex.repo_dir, ex.base_sha, ex.head_sha, options, settings=settings, agent_runner=analysts
            )
        else:
            final = run_agentic_review(
                ex.repo_dir,
                ex.base_sha,
                ex.head_sha,
                options,
                settings=settings,
                llm=gemini_only(settings),
                cache=LLMCache(settings.llm_cache_dir),
                agent_runner=analysts,
            )
            row["agent_log"] = json.loads((out / mode / "agents.json").read_text(encoding="utf-8"))
        row[mode] = {"final": final.model_dump(mode="json"), "wall_s": time.perf_counter() - started}
    return row


def load_rows(path: Path) -> dict[str, dict[str, Any]]:
    """Rows already computed, by example id."""
    if not path.is_file():
        return {}
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return {row["example_id"]: row for row in rows}


def to_records(rows: dict[str, Any], examples: Sequence[ManifestExample], mode: str) -> list[ExampleResult]:
    """Rows of one mode in the format of the frozen metrics."""
    return [
        ExampleResult(example=ex, final=rows[ex.id][mode]["final"], wall_s=rows[ex.id][mode]["wall_s"])
        for ex in examples
        if ex.id in rows
    ]


def summarise(rows: dict[str, Any], examples: Sequence[ManifestExample]) -> dict[str, Any]:
    """Metrics of both modes, and what the agents changed."""
    records = {mode: to_records(rows, examples, mode) for mode in MODES}
    changed = []
    counts = {"confirmed": 0, "not_confirmed": 0, "duplicate": 0, "accepted": 0, "refused": 0}
    states: dict[str, int] = {}
    for ex in examples:
        if ex.id not in rows:
            continue
        log = rows[ex.id]["agent_log"]
        states[log["status"]] = states.get(log["status"], 0) + 1
        for remark in log["remarks"]:
            counts[remark["status"]] += 1
        for decision in log["decisions"]:
            if decision["proposed"] != decision["before"]:
                counts["accepted" if decision["accepted"] else "refused"] += 1
        before, after = (rows[ex.id][m]["final"]["verdict"] for m in MODES)
        if before != after:
            changed.append({"id": ex.id, "kind": ex.kind, "rules": before, "agents": after})
    return {
        "split": SPLIT,
        "n_examples": len(records["rules"]),
        "agent_status": states,
        "agent_counts": counts,
        "verdicts_changed": changed,
        **{mode: evaluate_run_summary(records[mode]) for mode in MODES},
        "paired_agents_minus_rules": compute_paired_comparison(records["agents"], records["rules"]),
    }


def to_markdown(summary: dict[str, Any]) -> str:
    """Short table for people."""
    lines = [
        f"# Agent mode against the default rules, DEV split ({summary['n_examples']} examples)",
        "",
        "Same analyser output for both modes. DEV only: these numbers are not comparable with TEST.",
        "",
        "| Measure | Default rules | Agents |",
        "|---|---|---|",
    ]
    getters: list[tuple[str, Any]] = [
        ("Micro F1", lambda m: m["micro"]["f1"]),
        ("Macro F1", lambda m: m["macro"]["f1"]),
        ("False positives per clean PR", lambda m: m["fp_per_negative"]),
        ("Verdict accuracy", lambda m: m["verdict_accuracy"]),
        ("Impact score AUC", lambda m: m["impact_score_auc"]),
    ]
    for label, get in getters:
        cells = [f"{get(summary[mode]):.3f}" if get(summary[mode]) is not None else "n/a" for mode in MODES]
        lines.append(f"| {label} | {cells[0]} | {cells[1]} |")
    counts = summary["agent_counts"]
    lines += [
        "",
        f"Agent runs by status: {summary['agent_status']}.",
        f"Severity changes: {counts['accepted']} accepted, {counts['refused']} refused.",
        f"New problems: {counts['confirmed']} confirmed by code, {counts['not_confirmed']} not confirmed, "
        f"{counts['duplicate']} already known.",
        "",
        "Verdicts changed by the agents:",
        "",
    ]
    lines += [
        f"- {c['id']} ({c['kind']}): {c['rules']} -> {c['agents']}" for c in summary["verdicts_changed"]
    ]
    return "\n".join(lines if summary["verdicts_changed"] else [*lines, "- none"]) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Run the missing examples, then write the summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None, help="Only the first N DEV examples")
    limit = parser.parse_args(argv).limit
    manifest = InjectionManifest.model_validate_json(MANIFEST.read_bytes())
    examples = [ex for ex in manifest.examples if ex.split == SPLIT][:limit]
    settings = load_settings()
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    results = RUN_DIR / "results.jsonl"
    rows = load_rows(results)
    for index, ex in enumerate(examples, start=1):
        if ex.id in rows:
            continue
        row = review_both(ex, settings)
        if model_was_missing(row["agent_log"]):
            print(f"STOP at {ex.id}: {row['agent_log']['problems']}", file=sys.stderr)
            return 1
        rows[ex.id] = row
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        verdicts = " -> ".join(row[mode]["final"]["verdict"] for mode in MODES)
        print(f"[{index}/{len(examples)}] {ex.id}: {verdicts}", file=sys.stderr, flush=True)
    summary = summarise(rows, examples)
    target = SUMMARY if limit is None else RUN_DIR / "partial"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    target.with_suffix(".md").write_text(to_markdown(summary), encoding="utf-8")
    print(to_markdown(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

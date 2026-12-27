"""Final test of agent mode: the 24 TEST examples, one time, next to the default rules.

Usage: python -m eval.agents_final_test

Protocol, written before the first review:
- the code of the agents is the committed one (the script stops if `src/` or `rules/` is modified);
- the agents were adjusted on DEV and on pull requests written by us, never on TEST;
- both modes read the same analyser output, the metrics are the frozen ones of `eval/metrics.py`;
- a finished run can never start again, and its result is reported whatever it is;
- an interrupted run (no more Gemini requests) continues with the examples that are missing.

Design note: this script never opens `eval/datasets/test_runs.jsonl`. That ledger belongs to the evaluation of
the default rules. Agent mode has its own record: the summary file, which blocks a second run.
"""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import eval.compare_agents_dev as dev
from eval.metrics import ExampleResult, compute_paired_comparison
from eval.oracle import InjectionManifest
from eval.report import load_run_records
from prreview.config import load_settings

SPLIT = "test"
RUN_DIR = dev.ROOT / "reports/eval/agents_test"
SUMMARY = dev.ROOT / "eval/results/agents/agents_test"


def committed_code() -> str:
    """SHA of the commit under test. Stops when the reviewed code differs from it."""

    def git(*args: str) -> str:
        done = subprocess.run(
            ["git", *args], cwd=dev.ROOT, capture_output=True, text=True, timeout=30, check=True
        )
        return done.stdout.strip()

    if git("status", "--porcelain", "--", "src", "rules"):
        raise SystemExit("src/ or rules/ is modified: commit first, the final test measures committed code.")
    return git("rev-parse", "HEAD")


def stored_records(config: str, manifest: InjectionManifest) -> list[ExampleResult]:
    """Rows of the evaluation of December 10-11, read only."""
    return load_run_records(f"{config}_{SPLIT}", manifest, reports_root=dev.ROOT / "reports/eval")


def findings(final: dict[str, Any]) -> tuple[str, int, list[str]]:
    """What must be equal between two runs of the default rules."""
    return final["verdict"], final["impact_score"], sorted(f["id"] for f in final["findings"])


def finish(rows: dict[str, Any], manifest: InjectionManifest, commit: str) -> dict[str, Any]:
    """Metrics of both modes, plus the comparison with one LLM alone (`b0_diff_llm`)."""
    examples = sorted((ex for ex in manifest.examples if ex.split == SPLIT), key=lambda ex: ex.id)
    summary = dev.summarise(rows, examples)
    agents = dev.to_records(rows, examples, "agents")
    old_rules = stored_records("b1_tools_only", manifest)
    summary["split"] = SPLIT
    summary["commit"] = commit
    summary["finished_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    summary["rules_differ_from_stored_test"] = [
        old.example.id
        for old in old_rules
        if old.final and findings(old.final) != findings(rows[old.example.id]["rules"]["final"])
    ]
    summary["paired_agents_minus_b0"] = compute_paired_comparison(
        agents, stored_records("b0_diff_llm", manifest)
    )
    return summary


def main() -> int:
    """Review the missing examples, then write the summary once."""
    if SUMMARY.with_suffix(".json").exists():
        raise SystemExit("The final test of the agents is already finished; it runs only once.")
    commit = committed_code()
    manifest = InjectionManifest.model_validate_json(dev.MANIFEST.read_bytes())
    examples = [ex for ex in manifest.examples if ex.split == SPLIT]
    dev.RUN_DIR = RUN_DIR  # `review_both` writes its working files there, away from the DEV run
    RUN_DIR.mkdir(parents=True, exist_ok=True)
    results, settings = RUN_DIR / "results.jsonl", load_settings()
    rows = dev.load_rows(results)
    if any(row["commit"] != commit for row in rows.values()):
        raise SystemExit("Some examples were reviewed with another commit: the run would mix two versions.")
    for index, ex in enumerate(examples, start=1):
        if ex.id in rows:
            continue
        row = {**dev.review_both(ex, settings), "commit": commit}
        if dev.model_was_missing(row["agent_log"]):
            print(f"STOP at {ex.id}: {row['agent_log']['problems']}", file=sys.stderr)
            return 1
        rows[ex.id] = row
        with results.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
        print(f"[{index}/{len(examples)}] {ex.id} done", file=sys.stderr, flush=True)
    summary = finish(rows, manifest, commit)
    SUMMARY.with_suffix(".json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    text = dev.to_markdown(summary).replace("DEV split", "TEST split")
    text = text.replace(
        "DEV only: these numbers are not comparable with TEST.", f"One run, commit {commit[:7]}."
    )
    SUMMARY.with_suffix(".md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

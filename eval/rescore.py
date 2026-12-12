"""Recompute the evaluation tables from the compact committed run files (Phase 7c).

`python eval/rescore.py --final` rebuilds the main TEST table (with the DEV-vs-TEST section and the
paired comparisons) without running any review: no model, no Docker, no dataset download.

How: the compact files `eval/results/runs/<run_id>.jsonl` (written by `eval/export_runs.py`) are laid
out in a temporary folder exactly like the raw `reports/eval/<run_id>/results.jsonl`, then the frozen
`eval/report.generate_reports` computes the metrics. Its output goes to a temporary folder too, so the
committed `eval/results/` is never overwritten. Same code + same inputs = the same numbers.
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.report import generate_reports, resolve_final_test_runs  # noqa: E402

DEFAULT_MANIFEST = Path("eval/datasets/injection_manifest.json")
DEFAULT_RUNS_DIR = Path("eval/results/runs")
DEFAULT_RESULTS_DIR = Path("eval/results")

# The headline numbers compared against the committed results (README table).
HEADLINE_KEYS: tuple[tuple[str, ...], ...] = (
    ("micro", "f1"),
    ("macro", "f1"),
    ("fp_per_negative",),
    ("verdict_accuracy",),
    ("impact_score_auc",),
)


def stage_runs(runs_dir: Path, staging: Path) -> list[str]:
    """Copy each compact file to `staging/<run_id>/results.jsonl`; return the run ids found."""
    run_ids: list[str] = []
    for path in sorted(runs_dir.glob("*.jsonl")):
        target = staging / path.stem
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target / "results.jsonl")
        run_ids.append(path.stem)
    return run_ids


def rescore(
    runs_dir: Path = DEFAULT_RUNS_DIR,
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    final: bool = True,
    quiet: bool = False,
) -> dict[str, Any]:
    """Recompute summaries (TEST runs with `final=True`, else DEV runs) from compact files."""
    with tempfile.TemporaryDirectory(prefix="prreview-rescore-") as tmp:
        staging = Path(tmp) / "reports"
        out_dir = Path(tmp) / "results"
        available = stage_runs(runs_dir, staging)
        if final:
            run_ids = resolve_final_test_runs(staging)
        else:
            run_ids = [r for r in available if r.endswith("_dev")]
        sink = io.StringIO() if quiet else sys.stdout
        with contextlib.redirect_stdout(sink):
            return generate_reports(
                run_ids,
                manifest_path=manifest_path,
                reports_root=staging,
                results_dir=out_dir,
                final_mode=final,
            )


def headline(summary: dict[str, Any]) -> dict[str, Any]:
    """Pick the headline numbers out of one run summary."""
    out: dict[str, Any] = {}
    for path in HEADLINE_KEYS:
        value: Any = summary
        for key in path:
            value = value[key]
        out[".".join(path)] = value
    return out


def compare_with_committed(result: dict[str, Any], results_dir: Path = DEFAULT_RESULTS_DIR) -> list[str]:
    """Return one line per run and number; lines starting with "DIFF" are mismatches."""
    lines: list[str] = []
    for run_id, summary in result["summaries"].items():
        committed = json.loads((results_dir / f"{run_id}.json").read_text(encoding="utf-8"))["summary"]
        new, old = headline(summary), headline(committed)
        for key in new:
            tag = "same" if new[key] == old[key] else "DIFF"
            lines.append(f"{tag} {run_id:20} {key:18} rescored={new[key]} committed={old[key]}")
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Recompute evaluation tables from compact run files.")
    parser.add_argument("--final", action="store_true", help="TEST runs (main table). Default: DEV runs.")
    parser.add_argument("--runs-dir", type=Path, default=DEFAULT_RUNS_DIR)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args(argv)

    result = rescore(args.runs_dir, manifest_path=args.manifest, final=args.final)
    lines = compare_with_committed(result)
    print("\n## Check against the committed eval/results\n")
    print("\n".join(lines))
    mismatches = sum(1 for line in lines if line.startswith("DIFF"))
    print(f"\n{len(lines) - mismatches} of {len(lines)} headline numbers identical.")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())

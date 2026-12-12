"""Export compact per-example results of the committed DEV and TEST runs (Phase 7c).

The raw run folders `reports/eval/<run_id>/` are git-ignored (worktrees, Markdown, traces: several
MB). This script keeps only what the metrics read, so the main table can be recomputed from git alone
with `python eval/rescore.py --final`:

- per example: id, split, config, verdict, impact score, seconds, cost counters;
- per finding: id, category, severity, introduced_by_pr, path and lines, and evidence reduced to the
  machine keys the oracle matches on (edges, cluster members, verifier status, rule id). No code
  snippets, no explanations, no absolute paths.

Usage: `python eval/export_runs.py` (writes `eval/results/runs/<run_id>.jsonl`).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.oracle import InjectionManifest  # noqa: E402

DEFAULT_MANIFEST = Path("eval/datasets/injection_manifest.json")
DEFAULT_REPORTS_ROOT = Path("reports/eval")
DEFAULT_OUT_DIR = Path("eval/results/runs")

RUN_IDS: tuple[str, ...] = tuple(
    f"{config}_{split}"
    for split in ("dev", "test")
    for config in ("b1_tools_only", "a1_no_verify", "a2_no_triage", "b3_full", "b0_diff_llm")
)

# Evidence keys the oracle and metrics read (eval/metrics.py); everything else is dropped.
_EVIDENCE_KEYS = frozenset({"edge", "edges", "added_edges", "members", "status", "rule_id", "cwe", "verdict"})
_COST_KEYS = (
    "tokens_in",
    "tokens_out",
    "llm_calls",
    "seconds",
    "verified_confirmed",
    "verified_downgraded",
    "verified_dropped",
)


def compact_evidence(ev: dict[str, Any]) -> dict[str, Any]:
    """Keep tool, kind and the machine keys of one evidence item."""
    raw = ev.get("data")
    data: dict[str, Any] = raw if isinstance(raw, dict) else {}
    kept = {k: data[k] for k in sorted(data) if k in _EVIDENCE_KEYS}
    return {"tool": ev.get("tool"), "kind": ev.get("kind"), "data": kept}


def compact_finding(f: dict[str, Any]) -> dict[str, Any]:
    """Keep identity, category, severity, location and compact evidence of one finding."""
    loc = f.get("location") or {}
    return {
        "id": f.get("id"),
        "category": f.get("category"),
        "severity": f.get("severity"),
        "introduced_by_pr": f.get("introduced_by_pr", True),
        "location": {k: loc.get(k) for k in ("path", "start_line", "end_line")},
        "evidence": [compact_evidence(ev) for ev in f.get("evidence") or [] if isinstance(ev, dict)],
    }


def compact_row(row: dict[str, Any], run_id: str, split: str) -> dict[str, Any]:
    """Turn one raw `results.jsonl` row into its compact form."""
    final = row.get("final") or {}
    cost = final.get("cost") or {}
    return {
        "example_id": row.get("example_id"),
        "split": split,
        "config": run_id.rsplit("_", 1)[0],
        "wall_s": row.get("wall_s", 0.0),
        "error": row.get("error"),
        "final": {
            "verdict": final.get("verdict"),
            "impact_score": final.get("impact_score"),
            "cost": {k: cost[k] for k in _COST_KEYS if k in cost},
            "findings": [compact_finding(f) for f in final.get("findings") or [] if isinstance(f, dict)],
        },
    }


def export_run(run_id: str, split_by_id: Mapping[str, str], reports_root: Path, out_dir: Path) -> int:
    """Write `out_dir/<run_id>.jsonl` in raw row order and return the number of rows."""
    raw = (reports_root / run_id / "results.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in raw if line.strip()]
    lines = [
        json.dumps(compact_row(r, run_id, split_by_id.get(str(r.get("example_id")), "?")), sort_keys=True)
        for r in rows
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{run_id}.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export compact per-example results of committed runs.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--reports-root", type=Path, default=DEFAULT_REPORTS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)

    manifest = InjectionManifest.model_validate_json(args.manifest.read_bytes())
    split_by_id = {e.id: e.split for e in manifest.examples}
    for run_id in RUN_IDS:
        n = export_run(run_id, split_by_id, args.reports_root, args.out_dir)
        print(f"{run_id:22} {n:3} rows -> {args.out_dir / (run_id + '.jsonl')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

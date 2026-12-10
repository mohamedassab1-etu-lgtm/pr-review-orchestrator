"""Generate Markdown summary tables, JSON metrics, and FN/FP error dumps (Phase 5c)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.metrics import ExampleResult, evaluate_run_summary, extract_error_cases  # noqa: E402
from eval.oracle import InjectionManifest  # noqa: E402

DEFAULT_MANIFEST = Path("eval/datasets/injection_manifest.json")
DEFAULT_REPORTS_ROOT = Path("reports/eval")
DEFAULT_RESULTS_DIR = Path("eval/results")


def load_run_records(
    run_id: str,
    manifest: InjectionManifest,
    *,
    reports_root: Path = DEFAULT_REPORTS_ROOT,
) -> list[ExampleResult]:
    """Load latest per-example records for ``run_id`` matched against the manifest."""
    results_path = reports_root / run_id / "results.jsonl"
    if not results_path.is_file():
        raise FileNotFoundError(f"Missing results.jsonl for run {run_id!r} at {results_path}")

    ex_by_id = {e.id: e for e in manifest.examples}
    latest_rows: dict[str, dict[str, Any]] = {}
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        ex_id = row.get("example_id")
        if isinstance(ex_id, str) and (ex_id not in latest_rows or row.get("error") is None):
            latest_rows[ex_id] = row

    records: list[ExampleResult] = []
    for ex_id in sorted(latest_rows):
        ex = ex_by_id.get(ex_id)
        if ex is None:
            continue
        row = latest_rows[ex_id]
        records.append(
            ExampleResult(
                example=ex,
                final=row.get("final") or {},
                wall_s=float(row.get("wall_s", 0.0)),
                error=row.get("error"),
            )
        )
    return records


def _format_run_markdown(
    run_id: str, summary: dict[str, Any], errors: dict[str, list[dict[str, Any]]]
) -> str:
    ci = summary["bootstrap_95ci"]
    micro = summary["micro"]
    macro = summary["macro"]
    cost = summary["cost_latency"]

    lines = [
        f"# Evaluation Report: `{run_id}`",
        "",
        "## Headline Metrics",
        f"- Examples: {summary['n_examples']} (errors: {summary['n_errors']})",
        f"- Micro P / R / F1: {micro['precision']:.3f} / {micro['recall']:.3f} / {micro['f1']:.3f} "
        f"(95% CI [{ci['micro_f1'][1]:.3f}, {ci['micro_f1'][2]:.3f}])",
        f"- Macro P / R / F1: {macro['precision']:.3f} / {macro['recall']:.3f} / {macro['f1']:.3f}",
        f"- FP per negative (>= medium, excl DEBT_untested): {summary['fp_per_negative']:.3f} "
        f"(95% CI [{ci['fp_per_negative'][1]:.3f}, {ci['fp_per_negative'][2]:.3f}])",
        f"- DEBT_untested rate on negatives (reported separately): {summary['debt_untested_neg_rate']:.3f}",
        f"- Hit@3: {summary['hit_at_3']:.3f}",
        f"- Verdict accuracy: {summary['verdict_accuracy']:.3f} "
        f"(95% CI [{ci['verdict_accuracy'][1]:.3f}, {ci['verdict_accuracy'][2]:.3f}])",
        f"- Impact-score ROC-AUC: {summary['impact_score_auc']}",
        f"- Grounding rate: {summary['grounding_rate']}",
        f"- Latency p50 / p95: {cost['latency_p50_s']:.2f}s / {cost['latency_p95_s']:.2f}s",
        f"- LLM usage: calls={int(cost['llm_calls'])}, "
        f"tokens_in={int(cost['tokens_in'])}, tokens_out={int(cost['tokens_out'])}",
        "",
        "## Per-Type Breakdown",
        "",
        "| Category | TP | FP | FN | Precision | Recall | F1 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for cat, row in sorted(summary["per_category"].items()):
        lines.append(
            f"| {cat} | {int(row['tp'])} | {int(row['fp'])} | {int(row['fn'])} | "
            f"{row['precision']:.3f} | {row['recall']:.3f} | {row['f1']:.3f} |"
        )

    lines.extend(
        [
            "",
            "## Verdict Confusion Matrix",
            "",
            "```json",
            json.dumps(summary["verdict_confusion_matrix"], indent=2),
            "```",
            "",
        ]
    )

    lines.extend(
        [
            f"## Error Analysis Dump (FN={len(errors['false_negatives'])}, "
            f"FP={len(errors['false_positives'])})",
            "",
        ]
    )
    lines.append("### False Negatives")
    if not errors["false_negatives"]:
        lines.append("- None")
    for fn in errors["false_negatives"]:
        lines.append(
            f"- `{fn['example_id']}` ({fn['host']}, {fn['kind']}, expected `{fn['expected_category']}` "
            f"in `{fn['expected_file']}`, tmpl=`{fn['template_id']}`, verdict=`{fn['verdict']}`, "
            f"impact={fn['impact_score']}): findings={fn['findings']}"
        )

    lines.append("")
    lines.append("### False Positives (>= medium, excluding DEBT_untested)")
    if not errors["false_positives"]:
        lines.append("- None")
    for fp in errors["false_positives"]:
        lines.append(
            f"- `{fp['example_id']}` ({fp['host']}, {fp['kind']}, expected `{fp['expected_category']}`, "
            f"verdict=`{fp['verdict']}`, impact={fp['impact_score']}): fp={fp['fp_findings']}"
        )
    lines.append("")
    return "\n".join(lines)


def generate_reports(
    run_ids: list[str],
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    reports_root: Path = DEFAULT_REPORTS_ROOT,
    results_dir: Path = DEFAULT_RESULTS_DIR,
) -> dict[str, Any]:
    """Compute metrics, write ``eval/results/<run_id>.md/.json`` and ``summary.md``."""
    manifest = InjectionManifest.model_validate_json(manifest_path.read_bytes())
    results_dir.mkdir(parents=True, exist_ok=True)
    all_summaries: dict[str, Any] = {}
    md_sections: list[str] = []

    for run_id in run_ids:
        records = load_run_records(run_id, manifest, reports_root=reports_root)
        summary = evaluate_run_summary(records)
        errors = extract_error_cases(records)
        payload = {"run_id": run_id, "summary": summary, "errors": errors}
        (results_dir / f"{run_id}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        md_text = _format_run_markdown(run_id, summary, errors)
        (results_dir / f"{run_id}.md").write_text(md_text, encoding="utf-8")
        all_summaries[run_id] = summary
        md_sections.append(md_text)

    combined_md = "\n---\n\n".join(md_sections)
    (results_dir / "summary.md").write_text(combined_md, encoding="utf-8")
    (results_dir / "summary.json").write_text(json.dumps(all_summaries, indent=2) + "\n", encoding="utf-8")
    print(combined_md)
    return all_summaries


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute evaluation tables and error analysis.")
    parser.add_argument("--runs", nargs="+", required=True, help="Run IDs under reports/eval/.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--reports-root", type=Path, default=DEFAULT_REPORTS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    args = parser.parse_args(argv)

    generate_reports(
        args.runs,
        manifest_path=args.manifest,
        reports_root=args.reports_root,
        results_dir=args.out_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Generate Markdown summary tables, paired comparisons, JSON metrics, and error dumps (Phase 6c/6g)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.metrics import (  # noqa: E402
    ExampleResult,
    compute_paired_comparison,
    evaluate_run_summary,
    extract_error_cases,
)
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
    other = summary["other"]
    cost = summary["cost_latency"]
    grounding = summary.get("grounding")

    grounding_str = (
        f"{grounding['rate']:.3f} ({grounding['confirmed']}/{grounding['checked']} confirmed, "
        f"{grounding['downgraded']} downgraded, {grounding['dropped']} dropped)"
        if grounding
        else "None (verify disabled or 0 checks)"
    )

    lines = [
        f"# Evaluation Report: `{run_id}`",
        "",
        "## Headline Metrics (Strict Primary Match)",
        f"- Examples: {summary['n_examples']} (errors: {summary['n_errors']})",
        f"- Micro P / R / F1 (6 labeled TP/FN, all >=medium FP incl `other`, excl `DEBT_untested`): "
        f"{micro['precision']:.3f} / {micro['recall']:.3f} / {micro['f1']:.3f} "
        f"(95% CI [{ci['micro_f1'][1]:.3f}, {ci['micro_f1'][2]:.3f}])",
        f"- Macro P / R / F1 (mean over 6 labeled types): "
        f"{macro['precision']:.3f} / {macro['recall']:.3f} / {macro['f1']:.3f}",
        f"- Cluster-aware overall recall (primary or cluster Evidence): "
        f"{summary['cluster_aware_recall']:.3f}",
        f"- Paired example accuracy (strict positive or clean negative): "
        f"{summary['paired_correct_rate']:.3f}",
        f"- FP / negative (headline, AR4 included, excl `DEBT_untested`): "
        f"{summary['fp_per_negative']:.3f} "
        f"(95% CI [{ci['fp_per_negative'][1]:.3f}, {ci['fp_per_negative'][2]:.3f}])",
        f"- FP / negative (AR4 advisory side-by-side, excl `AR4` & `DEBT_untested`): "
        f"{summary['fp_per_negative_advisory_ar4']:.3f} "
        f"(95% CI [{ci['fp_per_negative_advisory_ar4'][1]:.3f}, "
        f"{ci['fp_per_negative_advisory_ar4'][2]:.3f}])",
        f"- `DEBT_untested` rate on negatives (reported separately): {summary['debt_untested_neg_rate']:.3f}",
        f"- Hit@3: {summary['hit_at_3']:.3f}",
        f"- Verdict accuracy: {summary['verdict_accuracy']:.3f} "
        f"(95% CI [{ci['verdict_accuracy'][1]:.3f}, {ci['verdict_accuracy'][2]:.3f}])",
        f"- Impact-score ROC-AUC: {summary['impact_score_auc']}",
        f"- Grounding rate: {grounding_str}",
        f"- Latency p50 / p95: {cost['latency_p50_s']:.2f}s / {cost['latency_p95_s']:.2f}s",
        f"- LLM usage: calls={int(cost['llm_calls'])}, "
        f"tokens_in={int(cost['tokens_in'])}, tokens_out={int(cost['tokens_out'])}",
        "",
        "## Per-Type Breakdown",
        "",
        "| Category | TP | FP | FN | Precision | Recall | F1 | Cluster Recall |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for cat, row in sorted(summary["per_category"].items()):
        lines.append(
            f"| {cat} | {int(row['tp'])} | {int(row['fp'])} | {int(row['fn'])} | "
            f"{row['precision']:.3f} | {row['recall']:.3f} | {row['f1']:.3f} | {row['cluster_recall']:.3f} |"
        )
    other_detail = ", ".join(f"{k}={v}" for k, v in other["by_category"].items()) or "none"
    lines.append(f"| other ({other_detail}) | 0 | {int(other['fp'])} | 0 | — | — | — | — |")

    lines.extend(
        [
            "",
            "## Verdict Confusion Matrix",
            "",
            "```json",
            json.dumps(summary["verdict_confusion_matrix"], indent=2),
            "```",
            "",
            f"## Error Analysis Dump (FN={len(errors['false_negatives'])}, "
            f"FP={len(errors['false_positives'])}, "
            f"VerdictErrors={len(errors['verdict_errors'])})",
            "",
            "### False Negatives",
        ]
    )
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
    lines.append("### Verdict Errors")
    if not errors["verdict_errors"]:
        lines.append("- None")
    for ve in errors["verdict_errors"]:
        lines.append(
            f"- `{ve['example_id']}` ({ve['host']}, {ve['kind']}, "
            f"expected_min=`{ve['expected_min_verdict']}`, "
            f"predicted=`{ve['predicted_verdict']}`, impact={ve['impact_score']}, tmpl=`{ve['template_id']}`)"
        )
    lines.append("")
    return "\n".join(lines)


def _format_comparison_section(
    all_summaries: dict[str, dict[str, Any]],
    records_by_run: dict[str, list[ExampleResult]],
    pairs: list[tuple[str, str]],
) -> tuple[str, dict[str, Any]]:
    lines = [
        "# Multi-Config Comparison Summary",
        "",
        "| Run ID | Micro F1 | Macro F1 | Cluster R | FP/neg (AR4 incl) | "
        "FP/neg (AR4 adv) | Verdict Acc | AUC | p50 / p95 (s) | LLM Calls | Tokens |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for rid, s in all_summaries.items():
        c = s["cost_latency"]
        tok = int(c["tokens_in"] + c["tokens_out"])
        lines.append(
            f"| `{rid}` | {s['micro']['f1']:.3f} | {s['macro']['f1']:.3f} | "
            f"{s['cluster_aware_recall']:.3f} | {s['fp_per_negative']:.3f} | "
            f"{s['fp_per_negative_advisory_ar4']:.3f} | {s['verdict_accuracy']:.3f} | "
            f"{s['impact_score_auc']} | {c['latency_p50_s']:.2f} / {c['latency_p95_s']:.2f} | "
            f"{int(c['llm_calls'])} | {tok} |"
        )

    paired_out: dict[str, Any] = {}
    active_pairs = [(a, b) for a, b in pairs if a in records_by_run and b in records_by_run]
    if active_pairs:
        lines.extend(
            [
                "",
                "## Paired Bootstrap Comparisons (95% CI, 1000 resamples over PRs)",
                "",
                "| Comparison | Micro F1 Δ [95% CI] | Paired Correct Δ [95% CI] | "
                "FP/neg Δ [95% CI] | Verdict Acc Δ [95% CI] |",
                "|---|---:|---:|---:|---:|",
            ]
        )
        for a, b in active_pairs:
            cmp_res = compute_paired_comparison(records_by_run[a], records_by_run[b])
            key = f"{a}_minus_{b}"
            paired_out[key] = cmp_res

            def _fmt(ci_trip: list[float]) -> str:
                return f"{ci_trip[0]:+.3f} [{ci_trip[1]:+.3f}, {ci_trip[2]:+.3f}]"

            lines.append(
                f"| `{a} - {b}` | {_fmt(cmp_res['micro_f1_diff'])} | "
                f"{_fmt(cmp_res['paired_correct_diff'])} | "
                f"{_fmt(cmp_res['fp_per_neg_diff'])} | "
                f"{_fmt(cmp_res['verdict_acc_diff'])} |"
            )
    lines.append("")
    return "\n".join(lines), paired_out


def resolve_final_test_runs(reports_root: Path = DEFAULT_REPORTS_ROOT) -> list[str]:
    """Select the available `*_test` run directories in standard order: b1, a1, a2, b3, b0."""
    ordered_candidates = (
        "b1_tools_only_test",
        "a1_no_verify_test",
        "a2_no_triage_test",
        "b3_full_test",
        "b0_diff_llm_test",
    )
    found = [rid for rid in ordered_candidates if (reports_root / rid / "results.jsonl").is_file()]
    if not found:
        raise FileNotFoundError(f"No TEST runs found under {reports_root}")
    return found


def _load_dev_summaries_for_final(
    test_run_ids: list[str],
    results_dir: Path,
    manifest: InjectionManifest,
    reports_root: Path,
) -> dict[str, dict[str, Any]]:
    dev_summaries: dict[str, dict[str, Any]] = {}
    for tid in test_run_ids:
        if not tid.endswith("_test"):
            continue
        did = f"{tid[:-5]}_dev"
        cached_json = results_dir / f"{did}.json"
        if cached_json.is_file():
            payload = json.loads(cached_json.read_text(encoding="utf-8"))
            if isinstance(payload, dict) and "summary" in payload:
                dev_summaries[did] = payload["summary"]
                continue
        if (reports_root / did / "results.jsonl").is_file():
            recs = load_run_records(did, manifest, reports_root=reports_root)
            dev_summaries[did] = evaluate_run_summary(recs)
    return dev_summaries


def _format_dev_vs_test_section(
    test_run_ids: list[str],
    all_summaries: dict[str, dict[str, Any]],
    dev_summaries: dict[str, dict[str, Any]],
) -> str:
    rows: list[str] = []
    for tid in test_run_ids:
        did = f"{tid[:-5]}_dev" if tid.endswith("_test") else f"{tid}_dev"
        ts = all_summaries.get(tid)
        ds = dev_summaries.get(did)
        if ts is None or ds is None:
            continue
        cfg = tid[:-5] if tid.endswith("_test") else tid
        rows.append(
            f"| `{cfg}` | {ds['micro']['f1']:.3f} | {ts['micro']['f1']:.3f} | "
            f"{ds['macro']['f1']:.3f} | {ts['macro']['f1']:.3f} | "
            f"{ds['fp_per_negative']:.3f} | {ts['fp_per_negative']:.3f} | "
            f"{ds['verdict_accuracy']:.3f} | {ts['verdict_accuracy']:.3f} |"
        )
    if not rows:
        return ""
    lines = [
        "## DEV (tuned) versus TEST",
        "",
        "Notice: the DEV split (`24` examples) was used for tuning thresholds and bug fixes; "
        "the TEST split (`24` untouched examples) is the reported final evaluation result.",
        "",
        "| Config | DEV Micro F1 | TEST Micro F1 | DEV Macro F1 | TEST Macro F1 | "
        "DEV FP/neg | TEST FP/neg | DEV Verdict Acc | TEST Verdict Acc |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
        *rows,
        "",
    ]
    return "\n".join(lines)


def generate_reports(
    run_ids: list[str],
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    reports_root: Path = DEFAULT_REPORTS_ROOT,
    results_dir: Path = DEFAULT_RESULTS_DIR,
    final_mode: bool = False,
) -> dict[str, Any]:
    """Compute metrics, paired comparisons, ``eval/results/<run_id>.md/.json``, and ``summary.md``."""
    manifest = InjectionManifest.model_validate_json(manifest_path.read_bytes())
    results_dir.mkdir(parents=True, exist_ok=True)
    all_summaries: dict[str, Any] = {}
    records_by_run: dict[str, list[ExampleResult]] = {}
    md_sections: list[str] = []

    for run_id in run_ids:
        records = load_run_records(run_id, manifest, reports_root=reports_root)
        records_by_run[run_id] = records
        summary = evaluate_run_summary(records)
        errors = extract_error_cases(records)
        payload = {"run_id": run_id, "summary": summary, "errors": errors}
        (results_dir / f"{run_id}.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        md_text = _format_run_markdown(run_id, summary, errors)
        (results_dir / f"{run_id}.md").write_text(md_text, encoding="utf-8")
        all_summaries[run_id] = summary
        md_sections.append(md_text)

    default_pairs: list[tuple[str, str]] = []
    if final_mode:
        default_pairs = [
            ("b3_full_test", "b1_tools_only_test"),
            ("b3_full_test", "a1_no_verify_test"),
            ("b3_full_test", "a2_no_triage_test"),
            ("b3_full_test", "b0_diff_llm_test"),
        ]
    else:
        default_pairs = [
            ("b3_full_dev", "b1_tools_only_dev"),
            ("b3_full_dev", "a1_no_verify_dev"),
            ("b3_full_dev", "a2_no_triage_dev"),
            ("b3_full_dev", "b0_diff_llm_dev"),
        ]

    cmp_md, paired_out = _format_comparison_section(all_summaries, records_by_run, default_pairs)
    dev_vs_test_md = ""
    if final_mode:
        dev_summaries = _load_dev_summaries_for_final(run_ids, results_dir, manifest, reports_root)
        dev_vs_test_md = _format_dev_vs_test_section(run_ids, all_summaries, dev_summaries)

    combined_md = (
        cmp_md
        + ("\n" + dev_vs_test_md if dev_vs_test_md else "")
        + "\n---\n\n"
        + "\n---\n\n".join(md_sections)
    )
    out_stem = "final_summary" if final_mode else "summary"
    (results_dir / f"{out_stem}.md").write_text(combined_md, encoding="utf-8")
    (results_dir / f"{out_stem}.json").write_text(
        json.dumps({"summaries": all_summaries, "paired": paired_out}, indent=2) + "\n",
        encoding="utf-8",
    )
    print(combined_md)
    return {"summaries": all_summaries, "paired": paired_out}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compute evaluation tables, paired CIs, and error dumps.")
    parser.add_argument("--runs", nargs="+", default=None, help="Run IDs under reports/eval/.")
    parser.add_argument("--final", action="store_true", help="Pick latest TEST runs automatically.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--reports-root", type=Path, default=DEFAULT_REPORTS_ROOT)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    args = parser.parse_args(argv)

    run_ids = args.runs
    if args.final:
        run_ids = resolve_final_test_runs(args.reports_root)
    if not run_ids:
        parser.error("Provide --runs <id ...> or pass --final")

    generate_reports(
        run_ids,
        manifest_path=args.manifest,
        reports_root=args.reports_root,
        results_dir=args.out_dir,
        final_mode=bool(args.final),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

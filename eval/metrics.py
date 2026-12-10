"""Pure evaluation metrics, ROC-AUC, bootstrap CIs, stability, and error analysis (Phase 5c)."""

from __future__ import annotations

import math
import random
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from eval.oracle import ManifestExample

SEVERITIES_GE_MEDIUM = frozenset({"medium", "high", "critical"})
EDGE_CATEGORIES = frozenset({"AR1_cycle", "AR2_layer_violation", "AR6_bypass"})
VERDICT_ORDER: dict[str, int] = {
    "approve": 0,
    "comment": 1,
    "request_changes": 2,
    "block": 3,
}


@dataclass(frozen=True)
class ExampleResult:
    """Pair of ground-truth ``ManifestExample`` and evaluated review dict (from ``final.json``)."""

    example: ManifestExample
    final: dict[str, Any]
    wall_s: float = 0.0
    error: str | None = None


def _norm_path(path: str | None) -> str:
    if not path:
        return ""
    cleaned = path.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def _finding_evidence_edges(finding: dict[str, Any]) -> set[tuple[str, str]]:
    edges: set[tuple[str, str]] = set()
    for ev in finding.get("evidence") or []:
        if not isinstance(ev, dict) or ev.get("tool") == "verifier":
            continue
        data = ev.get("data") or {}
        if not isinstance(data, dict):
            continue
        single = data.get("edge")
        if isinstance(single, (list, tuple)) and len(single) == 2:
            edges.add((str(single[0]), str(single[1])))
        for key in ("added_edges", "edges"):
            seq = data.get(key)
            if isinstance(seq, (list, tuple)):
                for pair in seq:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        edges.add((str(pair[0]), str(pair[1])))
    return edges


def finding_matches_example(finding: dict[str, Any], example: ManifestExample) -> bool:
    """Return True if a predicted finding matches the positive ground-truth label."""
    if example.category is None:
        return False
    if finding.get("category") != example.category:
        return False
    if not finding.get("introduced_by_pr", True):
        return False

    f_path = _norm_path(str((finding.get("location") or {}).get("path", "")))
    ex_path = _norm_path(example.file)
    if ex_path and f_path != ex_path:
        return False

    if example.category in EDGE_CATEGORIES and example.edge is not None:
        edges = _finding_evidence_edges(finding)
        if tuple(example.edge) not in edges:
            return False
    return True


def _prf1(tp: int, fp: int, fn: int) -> dict[str, float]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0.0 else 0.0
    return {
        "tp": float(tp),
        "fp": float(fp),
        "fn": float(fn),
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1": round(f1, 4),
    }


def _active_findings(final: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in final.get("findings") or []:
        if not isinstance(f, dict):
            continue
        if not f.get("introduced_by_pr", True):
            continue
        if f.get("severity") in SEVERITIES_GE_MEDIUM:
            out.append(f)
    return out


def compute_per_type_metrics(records: Sequence[ExampleResult]) -> dict[str, Any]:
    """Compute per-category P/R/F1, micro average, macro average, and negative-control FP rates."""
    pos_cats = sorted({r.example.category for r in records if r.example.category is not None})
    per_cat: dict[str, dict[str, float]] = {}

    total_tp = 0
    total_fp = 0
    total_fn = 0

    for cat in pos_cats:
        tp = 0
        fn = 0
        fp = 0
        for rec in records:
            findings = [f for f in _active_findings(rec.final) if f.get("category") == cat]
            if rec.example.category == cat:
                matched = [f for f in findings if finding_matches_example(f, rec.example)]
                if matched:
                    tp += 1
                    fp += max(0, len(findings) - len(matched))
                else:
                    fn += 1
                    fp += len(findings)
            else:
                fp += len(findings)

        per_cat[cat] = _prf1(tp, fp, fn)
        total_tp += tp
        total_fp += fp
        total_fn += fn

    # Also count FPs in non-positive categories >= medium (excluding DEBT_untested).
    extra_fp = 0
    for rec in records:
        for f in _active_findings(rec.final):
            f_cat = str(f.get("category", ""))
            if f_cat not in pos_cats and f_cat != "DEBT_untested":
                extra_fp += 1

    neg_records = [r for r in records if r.example.category is None]
    neg_fp_ge_med = sum(
        1 for r in neg_records for f in _active_findings(r.final) if f.get("category") != "DEBT_untested"
    )
    neg_debt_untested = sum(
        1
        for r in neg_records
        if any(f.get("category") == "DEBT_untested" for f in (r.final.get("findings") or []))
    )

    macro_p = sum(v["precision"] for v in per_cat.values()) / len(per_cat) if per_cat else 0.0
    macro_r = sum(v["recall"] for v in per_cat.values()) / len(per_cat) if per_cat else 0.0
    macro_f1 = sum(v["f1"] for v in per_cat.values()) / len(per_cat) if per_cat else 0.0

    return {
        "per_category": per_cat,
        "micro": _prf1(total_tp, total_fp + extra_fp, total_fn),
        "macro": {
            "precision": round(macro_p, 4),
            "recall": round(macro_r, 4),
            "f1": round(macro_f1, 4),
        },
        "extra_non_target_fp": extra_fp,
        "neg_examples": len(neg_records),
        "fp_per_negative": round(neg_fp_ge_med / len(neg_records), 4) if neg_records else 0.0,
        "debt_untested_neg_rate": round(neg_debt_untested / len(neg_records), 4) if neg_records else 0.0,
    }


def compute_hit_at_3(records: Sequence[ExampleResult]) -> float:
    """Fraction of positive examples whose ground-truth regression appears in top 3 findings."""
    positives = [r for r in records if r.example.category is not None]
    if not positives:
        return 0.0
    hits = 0
    for rec in positives:
        top3 = [
            f
            for f in (rec.final.get("findings") or [])[:3]
            if isinstance(f, dict) and f.get("severity") in SEVERITIES_GE_MEDIUM
        ]
        if any(finding_matches_example(f, rec.example) for f in top3):
            hits += 1
    return round(hits / len(positives), 4)


def _verdict_satisfies(predicted: str, expected_min: str) -> bool:
    pred_rank = VERDICT_ORDER.get(predicted, -1)
    if pred_rank < 0:
        return False
    if expected_min == "approve_or_comment":
        return predicted in ("approve", "comment")
    req_rank = VERDICT_ORDER.get(expected_min, 99)
    return pred_rank >= req_rank


def compute_verdict_accuracy(records: Sequence[ExampleResult]) -> dict[str, Any]:
    """Compute verdict accuracy against ``expected_min_verdict`` plus confusion matrix."""
    if not records:
        return {"accuracy": 0.0, "correct": 0, "total": 0, "confusion_matrix": {}}
    correct = 0
    confusion: dict[str, Counter[str]] = {}
    for rec in records:
        pred = str(rec.final.get("verdict", ""))
        exp = rec.example.expected_min_verdict
        if _verdict_satisfies(pred, exp):
            correct += 1
        confusion.setdefault(exp, Counter())[pred] += 1
    return {
        "accuracy": round(correct / len(records), 4),
        "correct": correct,
        "total": len(records),
        "confusion_matrix": {k: dict(sorted(v.items())) for k, v in sorted(confusion.items())},
    }


def compute_impact_auc(records: Sequence[ExampleResult]) -> float | None:
    """Compute ROC-AUC of ``impact_score`` separating positives vs negatives with ties handled."""
    scored = [
        (float(r.final.get("impact_score", 0.0)), 1 if r.example.category is not None else 0) for r in records
    ]
    n_pos = sum(label for _score, label in scored)
    n_neg = len(scored) - n_pos
    if n_pos == 0 or n_neg == 0:
        return None

    # Sort ascending by score and assign average ranks (1-indexed) to ties.
    ordered = sorted(scored, key=lambda x: x[0])
    ranks_pos = 0.0
    idx = 0
    while idx < len(ordered):
        j = idx + 1
        while j < len(ordered) and ordered[j][0] == ordered[idx][0]:
            j += 1
        avg_rank = (idx + 1 + j) / 2.0
        for k in range(idx, j):
            if ordered[k][1] == 1:
                ranks_pos += avg_rank
        idx = j

    u_stat = ranks_pos - (n_pos * (n_pos + 1) / 2.0)
    return round(u_stat / (n_pos * n_neg), 4)


def compute_grounding_rate(records: Sequence[ExampleResult]) -> float | None:
    """Compute verifier confirmed rate across verified checks (None when unverified)."""
    total_confirmed = 0
    total_checked = 0
    for rec in records:
        cost = rec.final.get("cost") or {}
        conf = int(cost.get("verified_confirmed", 0) or 0)
        down = int(cost.get("verified_downgraded", 0) or 0)
        drop = int(cost.get("verified_dropped", 0) or 0)
        total_confirmed += conf
        total_checked += conf + down + drop
    if total_checked == 0:
        return None
    return round(total_confirmed / total_checked, 4)


def _percentile(sorted_vals: Sequence[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return float(sorted_vals[0])
    pos = q * (len(sorted_vals) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(sorted_vals[lo])
    frac = pos - lo
    return float(sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac)


def compute_cost_and_latency(records: Sequence[ExampleResult]) -> dict[str, float]:
    """Summarize p50/p95 wall latency and cumulative LLM token/call usage."""
    times = sorted(float(r.wall_s or (r.final.get("cost") or {}).get("seconds", 0.0)) for r in records)
    tok_in = sum(float((r.final.get("cost") or {}).get("tokens_in", 0.0)) for r in records)
    tok_out = sum(float((r.final.get("cost") or {}).get("tokens_out", 0.0)) for r in records)
    calls = sum(float((r.final.get("cost") or {}).get("llm_calls", 0.0)) for r in records)
    return {
        "latency_p50_s": round(_percentile(times, 0.50), 4),
        "latency_p95_s": round(_percentile(times, 0.95), 4),
        "tokens_in": float(tok_in),
        "tokens_out": float(tok_out),
        "llm_calls": float(calls),
    }


def jaccard_stability(runs: Sequence[Sequence[set[str]]]) -> float:
    """Compute mean pairwise Jaccard similarity of finding-ID sets across repeated runs per PR."""
    if len(runs) < 2:
        return 1.0
    n_prs = len(runs[0])
    if n_prs == 0:
        return 1.0
    scores: list[float] = []
    for pr_idx in range(n_prs):
        for i in range(len(runs)):
            for j in range(i + 1, len(runs)):
                a = runs[i][pr_idx]
                b = runs[j][pr_idx]
                if not a and not b:
                    scores.append(1.0)
                else:
                    scores.append(len(a & b) / len(a | b))
    return round(sum(scores) / len(scores), 4) if scores else 1.0


def bootstrap_ci(
    records: Sequence[ExampleResult],
    stat_fn: Callable[[Sequence[ExampleResult]], float],
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Return ``(point_estimate, ci_low_2_5, ci_high_97_5)`` via PR-level bootstrap."""
    point = float(stat_fn(records))
    if not records:
        return point, point, point
    rng = random.Random(seed)
    n = len(records)
    vals: list[float] = []
    for _ in range(n_boot):
        sample = [records[rng.randrange(n)] for _ in range(n)]
        vals.append(float(stat_fn(sample)))
    vals.sort()
    return (
        round(point, 4),
        round(_percentile(vals, 0.025), 4),
        round(_percentile(vals, 0.975), 4),
    )


def paired_bootstrap_diff(
    records_a: Sequence[ExampleResult],
    records_b: Sequence[ExampleResult],
    stat_fn: Callable[[Sequence[ExampleResult]], float],
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> tuple[float, float, float]:
    """Compute paired bootstrap CI of ``stat_fn(A) - stat_fn(B)`` aligned on example ID."""
    by_id_b = {r.example.id: r for r in records_b}
    paired = [(ra, by_id_b[ra.example.id]) for ra in records_a if ra.example.id in by_id_b]
    if not paired:
        return 0.0, 0.0, 0.0
    pa = [a for a, _b in paired]
    pb = [b for _a, b in paired]
    point = float(stat_fn(pa)) - float(stat_fn(pb))
    rng = random.Random(seed)
    n = len(paired)
    diffs: list[float] = []
    for _ in range(n_boot):
        idxs = [rng.randrange(n) for _ in range(n)]
        sa = [pa[i] for i in idxs]
        sb = [pb[i] for i in idxs]
        diffs.append(float(stat_fn(sa)) - float(stat_fn(sb)))
    diffs.sort()
    return (
        round(point, 4),
        round(_percentile(diffs, 0.025), 4),
        round(_percentile(diffs, 0.975), 4),
    )


def extract_error_cases(records: Sequence[ExampleResult]) -> dict[str, list[dict[str, Any]]]:
    """Collect every false negative and every >=medium false positive (excluding DEBT_untested)."""
    false_negatives: list[dict[str, Any]] = []
    false_positives: list[dict[str, Any]] = []

    for rec in sorted(records, key=lambda r: r.example.id):
        ex = rec.example
        active = _active_findings(rec.final)
        verdict = rec.final.get("verdict", "")
        impact = rec.final.get("impact_score", 0)

        if ex.category is not None:
            matched = [f for f in active if finding_matches_example(f, ex)]
            if not matched:
                false_negatives.append(
                    {
                        "example_id": ex.id,
                        "split": ex.split,
                        "kind": ex.kind,
                        "host": ex.host_repo,
                        "expected_category": ex.category,
                        "expected_file": ex.file,
                        "expected_edge": list(ex.edge) if ex.edge else None,
                        "template_id": ex.template_id,
                        "verdict": verdict,
                        "impact_score": impact,
                        "findings": [
                            {
                                "id": f.get("id"),
                                "category": f.get("category"),
                                "severity": f.get("severity"),
                                "path": (f.get("location") or {}).get("path"),
                            }
                            for f in (rec.final.get("findings") or [])
                        ],
                    }
                )
            extra = [f for f in active if f not in matched and f.get("category") != "DEBT_untested"]
        else:
            extra = [f for f in active if f.get("category") != "DEBT_untested"]

        if extra:
            false_positives.append(
                {
                    "example_id": ex.id,
                    "split": ex.split,
                    "kind": ex.kind,
                    "host": ex.host_repo,
                    "expected_category": ex.category,
                    "expected_file": ex.file,
                    "verdict": verdict,
                    "impact_score": impact,
                    "fp_findings": [
                        {
                            "id": f.get("id"),
                            "category": f.get("category"),
                            "severity": f.get("severity"),
                            "path": (f.get("location") or {}).get("path"),
                        }
                        for f in extra
                    ],
                }
            )

    return {"false_negatives": false_negatives, "false_positives": false_positives}


def evaluate_run_summary(
    records: Sequence[ExampleResult],
    *,
    n_boot: int = 1000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute complete metrics report with 95% bootstrap CIs for a benchmark run."""
    base = compute_per_type_metrics(records)
    hit3 = compute_hit_at_3(records)
    verdict_stats = compute_verdict_accuracy(records)
    auc = compute_impact_auc(records)
    grounding = compute_grounding_rate(records)
    cost = compute_cost_and_latency(records)

    micro_f1_ci = bootstrap_ci(
        records,
        lambda rs: compute_per_type_metrics(rs)["micro"]["f1"],
        n_boot=n_boot,
        seed=seed,
    )
    fp_neg_ci = bootstrap_ci(
        records,
        lambda rs: compute_per_type_metrics(rs)["fp_per_negative"],
        n_boot=n_boot,
        seed=seed,
    )
    verdict_acc_ci = bootstrap_ci(
        records,
        lambda rs: compute_verdict_accuracy(rs)["accuracy"],
        n_boot=n_boot,
        seed=seed,
    )

    return {
        "n_examples": len(records),
        "n_errors": sum(1 for r in records if r.error is not None),
        "per_category": base["per_category"],
        "micro": base["micro"],
        "macro": base["macro"],
        "fp_per_negative": base["fp_per_negative"],
        "debt_untested_neg_rate": base["debt_untested_neg_rate"],
        "hit_at_3": hit3,
        "verdict_accuracy": verdict_stats["accuracy"],
        "verdict_confusion_matrix": verdict_stats["confusion_matrix"],
        "impact_score_auc": auc,
        "grounding_rate": grounding,
        "cost_latency": cost,
        "bootstrap_95ci": {
            "micro_f1": list(micro_f1_ci),
            "fp_per_negative": list(fp_neg_ci),
            "verdict_accuracy": list(verdict_acc_ci),
        },
    }

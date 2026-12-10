"""Unit tests for Phase 5c evaluation metrics, ROC-AUC, bootstrap CIs, resumability, and TEST guard."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.metrics import (  # noqa: E402
    ExampleResult,
    bootstrap_ci,
    compute_cost_and_latency,
    compute_grounding_rate,
    compute_hit_at_3,
    compute_impact_auc,
    compute_per_type_metrics,
    compute_verdict_accuracy,
    extract_error_cases,
    jaccard_stability,
    paired_bootstrap_diff,
)
from eval.oracle import InjectionManifest, ManifestExample  # noqa: E402
from eval.run_benchmark import run_benchmark  # noqa: E402


def _ex(
    ex_id: str,
    cat: str | None,
    *,
    file: str | None = "src/a.py",
    edge: tuple[str, str] | None = None,
    exp_v: str = "request_changes",
) -> ManifestExample:
    kind = cat or "ctrl_reformat"
    if cat is None:
        exp_v = "approve_or_comment"
    return ManifestExample(
        id=ex_id,
        split="dev",
        kind=kind,  # type: ignore[arg-type]
        host_repo="toy",
        repo_dir="data/repos/toy_host/repo",
        base_sha="a" * 40,
        head_sha="b" * 40,
        category=cat,
        file=file,
        edge=edge,
        expected_min_verdict=exp_v,  # type: ignore[arg-type]
    )


def test_hand_computed_metrics_auc_hit3_grounding_and_stability() -> None:
    ex1 = _ex("e1", "AR1_cycle", file="src/a.py", edge=("pkg.a", "pkg.b"), exp_v="comment")
    ex2 = _ex("e2", "AR1_cycle", file="src/b.py", edge=("pkg.b", "pkg.c"), exp_v="comment")
    ex3 = _ex("e3", "SEC_sast", file="src/c.py", exp_v="request_changes")
    ex4 = _ex("e4", None, file="src/d.py", exp_v="approve_or_comment")
    ex5 = _ex("e5", None, file="src/e.py", exp_v="approve_or_comment")

    records = [
        ExampleResult(
            ex1,
            {
                "verdict": "comment",
                "impact_score": 40,
                "findings": [
                    {
                        "id": "AR1_cycle:1111111111111111",
                        "category": "AR1_cycle",
                        "severity": "medium",
                        "location": {"path": "src/a.py"},
                        "evidence": [{"tool": "networkx", "data": {"added_edges": [["pkg.a", "pkg.b"]]}}],
                    }
                ],
                "cost": {
                    "verified_confirmed": 1,
                    "verified_downgraded": 0,
                    "verified_dropped": 0,
                    "tokens_in": 100,
                    "tokens_out": 20,
                    "llm_calls": 1,
                },
            },
            wall_s=1.0,
        ),
        ExampleResult(
            ex2,
            {
                # Wrong edge -> FN for AR1 AND FP for AR1!
                "verdict": "approve",
                "impact_score": 10,
                "findings": [
                    {
                        "id": "AR1_cycle:2222222222222222",
                        "category": "AR1_cycle",
                        "severity": "medium",
                        "location": {"path": "src/b.py"},
                        "evidence": [{"tool": "networkx", "data": {"added_edges": [["pkg.b", "pkg.wrong"]]}}],
                    }
                ],
                "cost": {
                    "verified_confirmed": 0,
                    "verified_downgraded": 0,
                    "verified_dropped": 1,
                    "tokens_in": 50,
                    "tokens_out": 10,
                    "llm_calls": 1,
                },
            },
            wall_s=2.0,
        ),
        ExampleResult(
            ex3,
            {
                "verdict": "request_changes",
                "impact_score": 60,
                "findings": [
                    {
                        "id": "SEC_sast:3333333333333333",
                        "category": "SEC_sast",
                        "severity": "high",
                        "location": {"path": "src/c.py"},
                        "evidence": [{"tool": "semgrep", "data": {}}],
                    }
                ],
                "cost": {"verified_confirmed": 1, "verified_downgraded": 0, "verified_dropped": 0},
            },
            wall_s=3.0,
        ),
        ExampleResult(
            ex4,
            {
                # Low DEBT_untested only -> ignored for >= medium FPs, counted separately
                "verdict": "approve",
                "impact_score": 5,
                "findings": [
                    {
                        "id": "DEBT_untested:4444444444444444",
                        "category": "DEBT_untested",
                        "severity": "low",
                        "location": {"path": "src/d.py"},
                        "evidence": [],
                    }
                ],
                "cost": {},
            },
            wall_s=4.0,
        ),
        ExampleResult(
            ex5,
            {
                # High AR4 FP on a negative control -> FP = 1, verdict fail
                "verdict": "block",
                "impact_score": 40,  # Tie with ex1!
                "findings": [
                    {
                        "id": "AR4_blast_radius:5555555555555555",
                        "category": "AR4_blast_radius",
                        "severity": "high",
                        "location": {"path": "src/e.py"},
                        "evidence": [],
                    }
                ],
                "cost": {},
            },
            wall_s=5.0,
        ),
    ]

    per_type = compute_per_type_metrics(records)
    assert per_type["per_category"]["AR1_cycle"] == {
        "tp": 1.0,
        "fp": 1.0,
        "fn": 1.0,
        "precision": 0.5,
        "recall": 0.5,
        "f1": 0.5,
        "cluster_tp": 1.0,
        "cluster_recall": 0.5,
    }
    assert per_type["per_category"]["SEC_sast"] == {
        "tp": 1.0,
        "fp": 0.0,
        "fn": 0.0,
        "precision": 1.0,
        "recall": 1.0,
        "f1": 1.0,
        "cluster_tp": 1.0,
        "cluster_recall": 1.0,
    }
    assert per_type["other"]["fp"] == 1.0
    assert per_type["other"]["by_category"] == {"AR4_blast_radius": 1}
    # micro: TP=2 (AR1+SEC), FP=1 (AR1) + 1 (other AR4) = 2, FN=1 => P=2/4=0.5, R=2/3=0.6667
    assert per_type["micro"]["tp"] == 2.0
    assert per_type["micro"]["fp"] == 2.0
    assert per_type["micro"]["fn"] == 1.0
    assert per_type["fp_per_negative"] == 0.5  # 1 >=medium FP across 2 negatives
    assert per_type["fp_per_negative_advisory_ar4"] == 0.0
    assert per_type["debt_untested_neg_rate"] == 0.5  # 1 negative with DEBT_untested out of 2

    # Hit@3: 2 of 3 positives matched in top 3 -> 0.6667
    assert compute_hit_at_3(records) == pytest.approx(0.6667, abs=1e-4)

    # Verdict accuracy: ex1(ok), ex2(approve<comment fail), ex3(ok), ex4(ok), ex5(block fail) -> 3/5=0.6
    vacc = compute_verdict_accuracy(records)
    assert vacc["accuracy"] == 0.6
    assert vacc["correct"] == 3

    # ROC-AUC hand check:
    # Scores: (ex4:5, 0), (ex2:10, 1), (ex1:40, 1), (ex5:40, 0), (ex3:60, 1)
    # Ranks: 5->1, 10->2, 40->3.5, 40->3.5, 60->5
    # sum_pos = 2 + 3.5 + 5 = 10.5; U = 10.5 - 3*4/2 = 4.5; AUC = 4.5 / (3*2) = 0.75
    assert compute_impact_auc(records) == 0.75

    # Grounding rate: 2 confirmed / (2 confirmed + 0 down + 1 drop) = 0.6667
    g_res = compute_grounding_rate(records)
    assert g_res is not None and g_res["rate"] == pytest.approx(0.6667, abs=1e-4)

    # Latency p50=3.0, p95=4.8 (0.95*(5-1)=3.8 -> 4.0 + 0.8*1.0 = 4.8)
    cl = compute_cost_and_latency(records)
    assert cl["latency_p50_s"] == 3.0
    assert cl["latency_p95_s"] == 4.8
    assert cl["tokens_in"] == 150.0 and cl["tokens_out"] == 30.0 and cl["llm_calls"] == 2.0

    # Jaccard stability
    assert jaccard_stability([[{"a", "b"}, {"c"}], [{"a", "b"}, {"c"}]]) == 1.0
    assert jaccard_stability([[{"a", "b"}], [{"a", "c"}]]) == pytest.approx(1.0 / 3.0, abs=1e-4)

    # Bootstrap CI + paired diff deterministic
    pt, lo, hi = bootstrap_ci(
        records, lambda rs: compute_verdict_accuracy(rs)["accuracy"], n_boot=200, seed=42
    )
    assert lo <= pt <= hi
    dp, dlo, dhi = paired_bootstrap_diff(
        records, records, lambda rs: compute_verdict_accuracy(rs)["accuracy"], n_boot=100, seed=42
    )
    assert (dp, dlo, dhi) == (0.0, 0.0, 0.0)

    # Error analysis dump
    errs = extract_error_cases(records)
    assert [e["example_id"] for e in errs["false_negatives"]] == ["e2"]
    assert {e["example_id"] for e in errs["false_positives"]} == {"e2", "e5"}
    assert {e["example_id"] for e in errs["verdict_errors"]} == {"e2", "e5"}


def test_runner_resumability_and_test_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "b1.yaml"
    cfg_path.write_text("run_id: b1_testcfg\nuse_llm: false\nverify: false\nmode: none\n", encoding="utf-8")
    manifest_path = tmp_path / "manifest.json"
    ex_dev = _ex("dev_01", "AR1_cycle").model_copy(update={"split": "dev"})
    ex_test = _ex("test_01", "AR1_cycle").model_copy(update={"split": "test"})
    manifest_path.write_text(
        InjectionManifest(examples=[ex_dev, ex_test]).model_dump_json(),
        encoding="utf-8",
    )
    ledger = tmp_path / "test_runs.jsonl"
    reports_root = tmp_path / "reports"

    # 1. --split test without --final refused
    with pytest.raises(RuntimeError, match="--final"):
        run_benchmark(
            config_path=cfg_path,
            split="test",
            final_flag=False,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
        )

    calls: list[str] = []

    class _FakeFinal:
        verdict = "comment"
        impact_score = 20
        findings: list[object] = []

        def model_dump_json(self) -> str:
            return json.dumps({"verdict": "comment", "impact_score": 20, "findings": [], "cost": {}})

    def _fake_run_review(_repo: str, _b: str, head: str, **_kw: object) -> _FakeFinal:
        calls.append(head)
        return _FakeFinal()

    monkeypatch.setattr("eval.run_benchmark.run_review", _fake_run_review)

    # 2. DEV resumability: pre-populate dev_01 as completed -> skipped!
    dev_dir = reports_root / "b1_testcfg_dev"
    dev_dir.mkdir(parents=True)
    (dev_dir / "results.jsonl").write_text(
        json.dumps({"example_id": "dev_01", "wall_s": 0.1, "error": None, "final": {"verdict": "comment"}})
        + "\n",
        encoding="utf-8",
    )
    run_benchmark(
        config_path=cfg_path,
        split="dev",
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
    )
    assert calls == []

    # 3. TEST with --final works once, writes ledger, and refuses duplicate second time
    run_benchmark(
        config_path=cfg_path,
        split="test",
        final_flag=True,
        manifest_path=manifest_path,
        reports_root=reports_root,
        ledger_path=ledger,
        git_dirty_fn=lambda: False,
    )
    assert len(calls) == 1
    assert ledger.is_file()

    with pytest.raises(RuntimeError, match="already completed"):
        run_benchmark(
            config_path=cfg_path,
            split="test",
            final_flag=True,
            manifest_path=manifest_path,
            reports_root=reports_root,
            ledger_path=ledger,
            git_dirty_fn=lambda: False,
        )


def test_report_final_includes_dev_versus_test_table(tmp_path: Path) -> None:
    from eval.report import generate_reports

    ex_dev = _ex("d1", "AR1_cycle", file="src/a.py", edge=("pkg.a", "pkg.b"), exp_v="comment").model_copy(
        update={"split": "dev"}
    )
    ex_test = _ex("t1", "AR1_cycle", file="src/a.py", edge=("pkg.a", "pkg.b"), exp_v="comment").model_copy(
        update={"split": "test"}
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        InjectionManifest(examples=[ex_dev, ex_test]).model_dump_json(),
        encoding="utf-8",
    )
    reports_root = tmp_path / "reports"
    results_dir = tmp_path / "results"
    (reports_root / "b1_tools_only_dev").mkdir(parents=True)
    (reports_root / "b1_tools_only_test").mkdir(parents=True)

    good_final = {
        "verdict": "comment",
        "impact_score": 25,
        "findings": [
            {
                "id": "AR1_cycle:1111111111111111",
                "category": "AR1_cycle",
                "severity": "medium",
                "location": {"path": "src/a.py"},
                "evidence": [{"tool": "networkx", "data": {"added_edges": [["pkg.a", "pkg.b"]]}}],
            }
        ],
        "cost": {},
    }
    (reports_root / "b1_tools_only_dev" / "results.jsonl").write_text(
        json.dumps({"example_id": "d1", "wall_s": 0.2, "error": None, "final": good_final}) + "\n",
        encoding="utf-8",
    )
    (reports_root / "b1_tools_only_test" / "results.jsonl").write_text(
        json.dumps({"example_id": "t1", "wall_s": 0.3, "error": None, "final": good_final}) + "\n",
        encoding="utf-8",
    )

    generate_reports(
        ["b1_tools_only_test"],
        manifest_path=manifest_path,
        reports_root=reports_root,
        results_dir=results_dir,
        final_mode=True,
    )
    final_md = (results_dir / "final_summary.md").read_text(encoding="utf-8")
    assert "## DEV (tuned) versus TEST" in final_md
    assert "b1_tools_only" in final_md
    assert "DEV split (`24` examples) was used for tuning" in final_md


def test_stress_verifier_tamper_modes_all_drop_wrongly_confirmed_is_zero(tmp_path: Path) -> None:
    from eval.stress_verifier import tamper_finding
    from prreview.schemas import Evidence, Finding, Location

    head = tmp_path / "head"
    (head / "src" / "pkg").mkdir(parents=True)
    (head / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (head / "src" / "pkg" / "a.py").write_text("import pkg.b\n", encoding="utf-8")
    (head / "src" / "pkg" / "b.py").write_text("def b(): return 1\n", encoding="utf-8")
    (head / "src" / "pkg" / "c.py").write_text("def c(): return 2\n", encoding="utf-8")

    f_ar = Finding(
        id="AR1_cycle:1111111111111111",
        agent="dependency",
        category="AR1_cycle",
        title="cycle",
        severity="high",
        confidence=0.9,
        location=Location(path="src/pkg/a.py", start_line=1, end_line=1),
        evidence=[Evidence(tool="networkx", kind="cycle", data={"added_edges": [["pkg.a", "pkg.b"]]})],
    )
    t_a = tamper_finding(f_ar, "a_shift_line_plus_20", head_dir=head, source_roots=["src"])
    t_b = tamper_finding(f_ar, "b_wrong_target_edge", head_dir=head, source_roots=["src"])
    t_d = tamper_finding(f_ar, "d_wrong_existing_file", head_dir=head, source_roots=["src"])
    assert t_a is not None and t_a.location.start_line == 21
    assert t_b is not None and t_b.evidence[0].data["added_edges"] == [["pkg.a", "pkg.c"]]
    assert t_d is not None and t_d.location.path != "src/pkg/a.py"

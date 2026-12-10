"""Unit, security, failure-policy, and Docker tests for the Phase 5a deterministic Verifier."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from prreview.agents.dependency.agent import analyze_dependencies
from prreview.agents.security.agent import analyze_security
from prreview.agents.security.semgrep_runner import find_semgrep_binary
from prreview.config import Settings
from prreview.graph import ReviewOptions, run_review
from prreview.llm import FakeLLM
from prreview.nodes.enrich import enrich_reports
from prreview.nodes.ingest import cleanup_worktrees, ingest_local
from prreview.nodes.verify import apply_verify_policy, verify_node
from prreview.observability.budget import BudgetGuard
from prreview.sandbox import (
    SANDBOX_LABEL,
    DockerUnavailable,
    SandboxError,
    SandboxTimeout,
    _run_container,
    run_verify_sandboxed,
)
from prreview.sandbox_entry import main as sandbox_entry_main
from prreview.schemas import (
    AgentReport,
    ChangedFile,
    Evidence,
    Finding,
    Location,
    PRContext,
    ReviewState,
)
from prreview.synthesis.synthesizer import template_summary
from prreview.verifier import (
    MAX_VERIFY_FINDINGS,
    MAX_VERIFY_PAYLOAD_BYTES,
    SandboxEnvelope,
    VerifyCheckItem,
    VerifyReport,
    verify_findings_pure,
)


def _make_pr(base_dir: Path, head_dir: Path, files: list[ChangedFile] | None = None) -> PRContext:
    details = files or []
    return PRContext(
        repo=str(base_dir),
        base_sha="a" * 40,
        head_sha="b" * 40,
        base_dir=str(base_dir),
        head_dir=str(head_dir),
        changed_files=[d.path for d in details],
        languages={"python": len(details)},
        file_details=details,
    )


def _make_finding(
    fid: str,
    category: Any,
    severity: Any,
    path: str,
    start_line: int,
    ev_tool: str = "networkx",
    ev_kind: str = "edge_list",
    ev_data: dict[str, Any] | None = None,
) -> Finding:
    agent_name: Any = (
        "security"
        if str(category).startswith("SEC_")
        else "debt"
        if str(category).startswith("DEBT_")
        else "dependency"
    )
    return Finding(
        id=fid,
        agent=agent_name,
        category=category,
        severity=severity,
        confidence=0.9,
        title=f"Finding {fid}",
        location=Location(path=path, start_line=start_line, end_line=start_line),
        evidence=[Evidence(tool=ev_tool, kind=ev_kind, data=ev_data or {})],
        introduced_by_pr=True,
    )


def test_ar_ast_recheck_confirmed_contradicted_inconclusive(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    for root in (base, head):
        (root / "pkg").mkdir(parents=True)
        (root / "pkg" / "__init__.py").write_text("", encoding="utf-8")
        (root / "pkg" / "db.py").write_text("def q(): return 1\n", encoding="utf-8")

    (base / "pkg" / "api.py").write_text(
        "from pkg import old_existing\n\ndef handle(): pass\n",
        encoding="utf-8",
    )
    (base / "pkg" / "old_existing.py").write_text("", encoding="utf-8")
    (head / "pkg" / "old_existing.py").write_text("", encoding="utf-8")
    (head / "pkg" / "api.py").write_text(
        "from pkg import old_existing\nfrom pkg import db\n\ndef handle(): pass\n",
        encoding="utf-8",
    )
    (head / "pkg" / "broken.py").write_text("def broken(:\n", encoding="utf-8")

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(path="pkg/api.py", status="M", category="source"),
            ChangedFile(path="pkg/broken.py", status="A", category="source"),
        ],
    )
    f_ok = _make_finding(
        "AR2_layer_violation:1111111111111111",
        "AR2_layer_violation",
        "high",
        "pkg/api.py",
        2,
        ev_data={"edge": ["pkg.api", "pkg.db"]},
    )
    f_missing = _make_finding(
        "AR1_cycle:2222222222222222",
        "AR1_cycle",
        "high",
        "pkg/api.py",
        3,
        ev_kind="cycle",
        ev_data={"added_edges": [["pkg.api", "pkg.nonexistent"]]},
    )
    f_preexisting = _make_finding(
        "AR6_bypass:3333333333333333",
        "AR6_bypass",
        "high",
        "pkg/api.py",
        1,
        ev_data={"edge": ["pkg.api", "pkg.old_existing"]},
    )
    f_syntax = _make_finding(
        "AR2_layer_violation:4444444444444444",
        "AR2_layer_violation",
        "high",
        "pkg/broken.py",
        1,
        ev_data={"edge": ["pkg.broken", "pkg.db"]},
    )

    rep = verify_findings_pure(pr, [f_ok, f_missing, f_preexisting, f_syntax])
    statuses = {c.finding_id: c for c in rep.checks}
    assert statuses[f_ok.id].status == "confirmed"
    assert statuses[f_ok.id].tool == "ast"
    assert statuses[f_missing.id].status == "contradicted"
    assert statuses[f_preexisting.id].status == "contradicted"
    assert statuses[f_syntax.id].status == "inconclusive"


def test_sec_sast_recheck_confirmed_contradicted_and_missing_semgrep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if find_semgrep_binary() is None:
        pytest.skip("semgrep binary not available in host environment")

    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()
    head.mkdir()
    (base / "app.py").write_text("def ok():\n    return 1\n", encoding="utf-8")
    (head / "app.py").write_text(
        "import subprocess\ndef run(cmd):\n    subprocess.run(cmd, shell=True)\n",
        encoding="utf-8",
    )
    (head / "clean.py").write_text("x = 1 + 2\n", encoding="utf-8")
    pr = _make_pr(base, head)

    f_hit = _make_finding(
        "SEC_sast:aaaa1111aaaa1111",
        "SEC_sast",
        "high",
        "app.py",
        3,
        ev_tool="semgrep",
        ev_kind="rule_match",
        ev_data={"rule_id": "py-subprocess-shell-true"},
    )
    f_miss = _make_finding(
        "SEC_sast:bbbb2222bbbb2222",
        "SEC_sast",
        "high",
        "clean.py",
        1,
        ev_tool="semgrep",
        ev_kind="rule_match",
        ev_data={"rule_id": "py-subprocess-shell-true"},
    )
    rep = verify_findings_pure(pr, [f_hit, f_miss])
    checks = {c.finding_id: c for c in rep.checks}
    assert checks[f_hit.id].status == "confirmed"
    assert checks[f_hit.id].tool == "semgrep"
    assert checks[f_miss.id].status == "contradicted"

    monkeypatch.setattr("prreview.verifier.find_semgrep_binary", lambda: None)
    rep_no_bin = verify_findings_pure(pr, [f_hit])
    assert rep_no_bin.checks[0].status == "inconclusive"


def test_debt_complexity_recheck_radon_confirmed_and_inconclusive(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base.mkdir()
    head.mkdir()
    branches = "\n".join(f"    elif x == {i}:\n        return {i}" for i in range(12))
    (head / "mod.py").write_text(
        f"def big(x):\n    if x == -1:\n        return -1\n{branches}\n    return 0\n"
        "def tiny(x):\n    return x\n",
        encoding="utf-8",
    )
    pr = _make_pr(base, head)

    f_high = _make_finding(
        "DEBT_complexity:1111aaaa1111aaaa",
        "DEBT_complexity",
        "medium",
        "mod.py",
        1,
        ev_tool="lizard",
        ev_kind="metric_delta",
        ev_data={"function": "big", "ccn_after": 13, "p90": 10.0},
    )
    f_low = _make_finding(
        "DEBT_complexity:2222bbbb2222bbbb",
        "DEBT_complexity",
        "low",
        "mod.py",
        28,
        ev_tool="lizard",
        ev_kind="metric_delta",
        ev_data={"function": "tiny", "ccn_after": 12, "p90": 10.0},
    )
    rep = verify_findings_pure(pr, [f_high, f_low])
    checks = {c.finding_id: c for c in rep.checks}
    assert checks[f_high.id].status == "confirmed"
    assert checks[f_high.id].tool == "radon"
    # Never contradicted for complexity (counting rules differ).
    assert checks[f_low.id].status == "inconclusive"


def test_non_verifiable_and_apply_policy_table() -> None:
    f_sec_secret = _make_finding("SEC_secret:1111111111111111", "SEC_secret", "critical", "a.py", 1)
    f_ar3 = _make_finding("AR3_coupling:2222222222222222", "AR3_coupling", "medium", "b.py", 1)
    f_ar4 = _make_finding("AR4_blast_radius:3333333333333333", "AR4_blast_radius", "medium", "c.py", 1)
    f_debt_untested = _make_finding("DEBT_untested:4444444444444444", "DEBT_untested", "low", "d.py", 1)
    f_conf = _make_finding("AR1_cycle:5555555555555555", "AR1_cycle", "high", "e.py", 1)
    f_inc = _make_finding("AR2_layer_violation:6666666666666666", "AR2_layer_violation", "high", "f.py", 1)
    f_drop = _make_finding("SEC_sast:7777777777777777", "SEC_sast", "high", "g.py", 1)

    rep = VerifyReport(
        checks=[
            VerifyCheckItem(finding_id=f_sec_secret.id, status="not_applicable", tool="none"),
            VerifyCheckItem(finding_id=f_ar3.id, status="not_applicable", tool="none"),
            VerifyCheckItem(finding_id=f_ar4.id, status="not_applicable", tool="none"),
            VerifyCheckItem(finding_id=f_debt_untested.id, status="not_applicable", tool="none"),
            VerifyCheckItem(finding_id=f_conf.id, status="confirmed", tool="ast"),
            VerifyCheckItem(finding_id=f_inc.id, status="inconclusive", tool="ast"),
            VerifyCheckItem(finding_id=f_drop.id, status="contradicted", tool="semgrep"),
        ]
    )
    out, confirmed, downgraded, dropped, dropped_ids = apply_verify_policy(
        [f_sec_secret, f_ar3, f_ar4, f_debt_untested, f_conf, f_inc, f_drop],
        rep,
    )
    assert (confirmed, downgraded, dropped) == (1, 1, 1)
    assert dropped_ids == [f_drop.id]
    by_id = {f.id: f for f in out}
    assert f_drop.id not in by_id
    assert by_id[f_conf.id].severity == "high"
    assert by_id[f_conf.id].evidence[-1].tool == "verifier"
    assert by_id[f_inc.id].severity == "medium"
    assert by_id[f_inc.id].evidence[-1].data["previous_severity"] == "high"
    assert by_id[f_sec_secret.id].severity == "critical"
    assert len(by_id[f_sec_secret.id].evidence) == 1


def test_malicious_verify_payload_rejected_host_and_container(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workdir = tmp_path / "work"
    base = workdir / "base"
    head = workdir / "head"
    base.mkdir(parents=True)
    head.mkdir(parents=True)
    pr = _make_pr(base, head)
    cfg = Settings(sandbox_mode="none", prreview_workdir=workdir)

    for bad_path in ("../etc/passwd", "--config=evil.py", "/etc/passwd"):
        bad_f = _make_finding("SEC_sast:8888888888888888", "SEC_sast", "high", bad_path, 1)
        with pytest.raises(SandboxError):
            run_verify_sandboxed(pr, [bad_f], settings=cfg)

        # Container-side rejection via sandbox_entry.main(["verify"]) directly
        envelope = SandboxEnvelope(pr=pr, payload={"findings": [bad_f.model_dump(mode="json")]})
        monkeypatch.setattr(sys, "stdin", io.StringIO(envelope.model_dump_json()))
        rc = sandbox_entry_main(["verify"])
        assert rc == 2
        captured = capsys.readouterr()
        assert "Invalid verify payload" in captured.err

    # Oversized payload rejected by host _run_container
    docker_cfg = Settings(sandbox_mode="docker", prreview_workdir=workdir)
    huge_payload = {"findings": [{"blob": "x" * (MAX_VERIFY_PAYLOAD_BYTES + 100)}]}
    with pytest.raises(SandboxError, match="exceeds"):
        _run_container(
            "verify",
            pr,
            VerifyReport,
            payload=huge_payload,
            settings=docker_cfg,
            docker_check_fn=lambda: None,
            ensure_image_fn=lambda _s: "prreview-sandbox:latest",
        )

    # Max-findings limit rejected
    too_many = [
        _make_finding(f"AR2_layer_violation:{i:016x}", "AR2_layer_violation", "high", "a.py", i + 1)
        for i in range(MAX_VERIFY_FINDINGS + 1)
    ]
    with pytest.raises(SandboxError):
        run_verify_sandboxed(pr, too_many, settings=cfg)


def test_verify_node_failure_policy_and_zero_cost_skip(tmp_path: Path) -> None:
    base = tmp_path / "b"
    head = tmp_path / "h"
    base.mkdir()
    head.mkdir()
    pr = _make_pr(base, head)

    f_ar = _make_finding("AR1_cycle:9999999999999999", "AR1_cycle", "medium", "a.py", 1)
    rep_ar = AgentReport(agent="dependency", status="ok", findings=[f_ar])
    state_ar: ReviewState = {"pr": pr, "enriched_reports": [rep_ar], "notices": [], "loops": 0}

    def _boom(*_args: Any) -> VerifyReport:
        raise DockerUnavailable("docker daemon down")

    res_fail = verify_node(state_ar, verify_enabled=True, verify_runner=_boom)
    assert len(res_fail["verified"]) == 1
    assert res_fail["verified"][0].id == f_ar.id
    assert res_fail["verified_dropped"] == 0
    assert any("Verifier unavailable" in n for n in res_fail["notices"])

    def _timeout(*_args: Any) -> VerifyReport:
        raise SandboxTimeout("timed out after 180s")

    res_timeout = verify_node(state_ar, verify_enabled=True, verify_runner=_timeout)
    assert len(res_timeout["verified"]) == 1
    assert any("Verifier unavailable" in n for n in res_timeout["notices"])

    # Zero-cost skip when no verifiable finding exists (SEC_secret only)
    f_secret = _make_finding("SEC_secret:aaaa0000aaaa0000", "SEC_secret", "critical", "a.py", 1)
    rep_sec = AgentReport(agent="security", status="ok", findings=[f_secret])
    state_sec: ReviewState = {"pr": pr, "enriched_reports": [rep_sec], "notices": [], "loops": 0}
    called: list[int] = []

    def _should_not_run(*_args: Any) -> VerifyReport:
        called.append(1)
        return VerifyReport()

    res_skip = verify_node(state_sec, verify_enabled=True, verify_runner=_should_not_run)
    assert called == []
    assert res_skip["verified"][0].id == f_secret.id


def test_triage_downgrade_notice_and_template_high_severity_fix(tmp_path: Path) -> None:
    base = tmp_path / "b"
    head = tmp_path / "h"
    base.mkdir()
    head.mkdir()
    (head / "app.py").write_text("import subprocess\nsubprocess.run(['echo', 'ok'])\n", encoding="utf-8")
    pr = _make_pr(base, head)

    f_sast = _make_finding(
        "SEC_sast:1234123412341234",
        "SEC_sast",
        "high",
        "app.py",
        2,
        ev_tool="semgrep",
        ev_kind="rule_match",
        ev_data={"rule_id": "py-subprocess-shell-true"},
    )
    rep_sec = AgentReport(agent="security", status="ok", findings=[f_sast])
    state: ReviewState = {"pr": pr, "notices": [], "llm_calls": 0, "tokens_in": 0, "tokens_out": 0}
    llm = FakeLLM(
        responses=[
            json.dumps(
                {
                    "verdict": "false_positive",
                    "reason": "uses constant list without shell=True",
                    "exploit_plausibility": "low",
                }
            )
        ]
    )
    enriched = enrich_reports(
        [rep_sec],
        state,
        llm=llm,
        budget=BudgetGuard(50000, 60.0),
        cache=None,
        use_llm=True,
        explain=False,
        triage=True,
    )
    assert any("LLM triage downgraded 1 finding(s)" in n and "(was high)" in n for n in enriched["notices"])
    triaged_f = enriched["enriched_reports"][0].findings[0]
    assert triaged_f.severity == "info"
    assert triaged_f.evidence[-1].data["previous_severity"] == "high"

    # template_summary high-severity phrasing check
    med_only = [_make_finding("AR3_coupling:abcdabcdabcdabcd", "AR3_coupling", "medium", "a.py", 1)]
    sum_med, _ = template_summary(med_only, "comment", 18)
    assert "high-severity" not in sum_med

    high_f = [_make_finding("AR2_layer_violation:abcdabcdabcdabcd", "AR2_layer_violation", "high", "a.py", 1)]
    sum_high, _ = template_summary(high_f, "request_changes", 40)
    assert "high-severity" in sum_high


def test_13_toy_branches_verdicts_identical_with_verify_true(toy_repo: Any, tmp_path: Path) -> None:
    expected = {
        "harmless/rename-local-var": "approve",
        "harmless/reformat": "approve",
        "harmless/docstring": "approve",
        "harmless/same-layer-import": "approve",
        "regress/ar1-cycle": "comment",
        "regress/ar2-layer-violation": "request_changes",
        "regress/ar6-bypass": "request_changes",
        "regress/ar3-coupling": "comment",
        "regress/ar4-blast-radius": "comment",
        "regress/ar5-god-module": "approve",
        "regress/ar7-api-break": "approve",
        "regress/sec-sql-injection": "request_changes",
        "regress/sec-secret": "block",
    }
    cfg = Settings(sandbox_mode="none", prreview_workdir=tmp_path / "work")
    for branch, head_sha in sorted(toy_repo.branches.items()):
        with_ver = run_review(
            toy_repo.repo_path,
            toy_repo.main_sha,
            head_sha,
            options=ReviewOptions(use_llm=False, verify=True, sandbox_mode="none", cleanup=True),
            settings=cfg,
        )
        assert with_ver.verdict == expected[branch], f"Verdict mismatch with verify=True on {branch}"
        if branch in ("regress/ar1-cycle", "regress/ar2-layer-violation", "regress/sec-sql-injection"):
            no_ver = run_review(
                toy_repo.repo_path,
                toy_repo.main_sha,
                head_sha,
                options=ReviewOptions(use_llm=False, verify=False, sandbox_mode="none", cleanup=True),
                settings=cfg,
            )
            assert with_ver.verdict == no_ver.verdict
            assert with_ver.impact_score == no_ver.impact_score
            assert with_ver.cost["verified_confirmed"] >= 1.0
            assert with_ver.cost["verified_dropped"] == 0.0


@pytest.mark.docker
def test_docker_verify_matches_none_and_cleans_up(toy_repo: Any, tmp_path: Path) -> None:
    workdir = tmp_path / "docker_verify_work"
    cfg_docker = Settings(sandbox_mode="docker", prreview_workdir=workdir)
    cfg_none = Settings(sandbox_mode="none", prreview_workdir=workdir)

    for branch, runner_fn in (
        ("regress/ar1-cycle", analyze_dependencies),
        ("regress/sec-sql-injection", analyze_security),
    ):
        pr = ingest_local(
            toy_repo.repo_path,
            toy_repo.main_sha,
            toy_repo.branches[branch],
            workdir=workdir,
            cleanup_on_error=True,
        )
        try:
            rep = runner_fn(pr, Path(pr.base_dir) / "architecture.yaml")
            assert rep.findings, f"Expected deterministic finding on {branch}"
            v_docker = run_verify_sandboxed(
                pr,
                rep.findings,
                config_path=Path(pr.base_dir) / "architecture.yaml",
                settings=cfg_docker,
            )
            v_none = run_verify_sandboxed(
                pr,
                rep.findings,
                config_path=Path(pr.base_dir) / "architecture.yaml",
                settings=cfg_none,
            )
            assert [(c.finding_id, c.status, c.tool) for c in v_docker.checks] == [
                (c.finding_id, c.status, c.tool) for c in v_none.checks
            ]
            assert any(c.status == "confirmed" for c in v_docker.checks)
        finally:
            cleanup_worktrees(toy_repo.repo_path, [Path(pr.base_dir), Path(pr.head_dir)])

    ps = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"label={SANDBOX_LABEL}"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert ps.stdout.strip() == ""

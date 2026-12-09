"""Unit tests for planner, merge (dedupe/cluster), scoring, synthesizer, and Markdown render."""

from __future__ import annotations

import json
import math

import pytest

from prreview.llm import FakeLLM
from prreview.nodes.plan import build_review_plan
from prreview.schemas import ChangedFile, Evidence, FinalReview, Finding, Location, PRContext
from prreview.synthesis.merge import merge_and_rank_findings
from prreview.synthesis.render import render_markdown
from prreview.synthesis.scoring import W_CAT, W_SEV, score_and_verdict
from prreview.synthesis.synthesizer import count_sentences, synthesize_summary


def _make_finding(
    fid: str,
    category: str,
    severity: str,
    *,
    confidence: float = 1.0,
    path: str = "src/app.py",
    start_line: int | None = 10,
    end_line: int | None = 10,
    evidence: list[Evidence] | None = None,
    introduced_by_pr: bool = True,
) -> Finding:
    agent = (
        "dependency"
        if category.startswith("AR")
        else ("debt" if category.startswith("DEBT_") else "security")
    )
    ev = evidence or [Evidence(tool="test", kind="fact", data={"k": fid})]
    return Finding(
        id=fid,
        agent=agent,  # type: ignore[arg-type]
        category=category,  # type: ignore[arg-type]
        title=f"Title {fid}",
        severity=severity,  # type: ignore[arg-type]
        confidence=confidence,
        location=Location(path=path, start_line=start_line, end_line=end_line),
        evidence=ev,
        introduced_by_pr=introduced_by_pr,
    )


def _dummy_pr(details: list[ChangedFile]) -> PRContext:
    return PRContext(
        repo="local/test",
        base_sha="a" * 40,
        head_sha="b" * 40,
        base_dir="/tmp/b",
        head_dir="/tmp/h",
        changed_files=[d.path for d in details],
        languages={"python": len(details)},
        file_details=details,
    )


def test_router_plan_rules() -> None:
    p_code = build_review_plan(
        _dummy_pr([ChangedFile(path="src/a.py", status="M", category="source", changed_ranges=[(1, 5)])])
    )
    assert p_code.run == ["dependency", "debt", "security"]
    assert p_code.skip_reasons == {}

    p_docs = build_review_plan(
        _dummy_pr([ChangedFile(path="README.md", status="M", category="docs", changed_ranges=[(1, 2)])])
    )
    assert p_docs.run == ["security"]
    assert set(p_docs.skip_reasons.keys()) == {"dependency", "debt"}

    p_empty = build_review_plan(_dummy_pr([]))
    assert p_empty.run == ["security"]
    assert "dependency" in p_empty.skip_reasons and "debt" in p_empty.skip_reasons


def test_merge_dedupe_and_cluster_real_ar1_ar2_root_edge() -> None:
    # 1. Dedupe same path + overlapping lines + same family -> keeps highest confidence & merges evidence
    s1 = _make_finding(
        "SEC_sast:1111111111111111",
        "SEC_sast",
        "high",
        confidence=0.70,
        path="src/db.py",
        start_line=10,
        end_line=12,
        evidence=[Evidence(tool="semgrep", kind="rule_match", data={"rule_id": "r1"})],
    )
    s2 = _make_finding(
        "SEC_sast:2222222222222222",
        "SEC_sast",
        "high",
        confidence=0.92,
        path="src/db.py",
        start_line=11,
        end_line=13,
        evidence=[Evidence(tool="semgrep", kind="rule_match", data={"rule_id": "r2"})],
    )
    # 2. Cluster AR1 + AR2 sharing the exact same root edge ["myapp.domain.pricing", "myapp.services.billing"]
    shared_edge = ["myapp.domain.pricing", "myapp.services.billing"]
    ar1 = _make_finding(
        "AR1_cycle:aaaaaaaaaaaaaaaa",
        "AR1_cycle",
        "high",
        confidence=0.95,
        path="src/myapp/domain/pricing.py",
        start_line=4,
        end_line=4,
        evidence=[
            Evidence(
                tool="networkx",
                kind="cycle",
                data={
                    "added_edges": [shared_edge],
                    "cycle_nodes": shared_edge,
                    "cycle_path": [*shared_edge, shared_edge[0]],
                },
            )
        ],
    )
    ar2 = _make_finding(
        "AR2_layer_violation:bbbbbbbbbbbbbbbb",
        "AR2_layer_violation",
        "high",
        confidence=0.95,
        path="src/myapp/domain/pricing.py",
        start_line=10,  # Different line so not deduped, must be clustered by edge
        end_line=10,
        evidence=[
            Evidence(
                tool="networkx",
                kind="layer_violation",
                data={"edge": shared_edge, "layers": ["domain", "application"]},
            )
        ],
    )

    merged = merge_and_rank_findings([s1, s2, ar2, ar1])
    assert len(merged) == 2
    by_cat = {f.category: f for f in merged}
    assert by_cat["SEC_sast"].confidence == 0.92
    assert len(by_cat["SEC_sast"].evidence) == 2

    cluster_primary = by_cat["AR1_cycle"]
    cluster_ev = [e for e in cluster_primary.evidence if e.tool == "merge" and e.kind == "cluster"]
    assert len(cluster_ev) == 1
    assert cluster_ev[0].data["members"] == [ar1.id, ar2.id]


@pytest.mark.parametrize(
    ("cases", "expected_impact", "expected_verdict"),
    [
        ([], 0, "approve"),
        # Info weighs 0
        ([("SEC_sast", "info", 1.0, True)], 0, "approve"),
        # Pre-existing (introduced_by_pr=False) excluded from score & verdict
        ([("SEC_secret", "critical", 1.0, False)], 0, "approve"),
        # Single medium AR1: risk = 3 * 0.95 * 1.5 = 4.275 -> round(100*(1-exp(-4.275/15))) = 25 -> comment
        (
            [("AR1_cycle", "medium", 0.95, True)],
            round(100 * (1 - math.exp(-(3 * 0.95 * 1.5) / 15))),
            "comment",
        ),
        # High AR2 -> request_changes regardless of impact < 50
        (
            [("AR2_layer_violation", "high", 0.95, True)],
            round(100 * (1 - math.exp(-(6 * 0.95 * 1.4) / 15))),
            "request_changes",
        ),
        # High AR6_bypass -> request_changes (per 4a decision)
        (
            [("AR6_bypass", "high", 0.95, True)],
            round(100 * (1 - math.exp(-(6 * 0.95 * 1.4) / 15))),
            "request_changes",
        ),
        # High SEC_sast -> request_changes (per 4a decision)
        (
            [("SEC_sast", "high", 0.85, True)],
            round(100 * (1 - math.exp(-(6 * 0.85 * 1.2) / 15))),
            "request_changes",
        ),
        # High AR4_blast_radius -> does NOT trigger request_changes (impact=32 -> comment)
        (
            [("AR4_blast_radius", "high", 0.95, True)],
            round(100 * (1 - math.exp(-(6 * 0.95 * 1.0) / 15))),
            "comment",
        ),
        # SEC_secret -> block
        ([("SEC_secret", "high", 0.9, True)], round(100 * (1 - math.exp(-(6 * 0.9 * 1.5) / 15))), "block"),
        # Critical confidence >= 0.7 -> block
        (
            [("DEBT_complexity", "critical", 0.75, True)],
            round(100 * (1 - math.exp(-(10 * 0.75 * 0.6) / 15))),
            "block",
        ),
    ],
)
def test_scoring_and_verdict_hand_computed_table(
    cases: list[tuple[str, str, float, bool]],
    expected_impact: int,
    expected_verdict: str,
) -> None:
    assert W_SEV["info"] == 0.0
    assert W_CAT["AR6_bypass"] == 1.4
    assert W_CAT["DEBT_untested"] == 0.5
    findings = [
        _make_finding(f"{cat}:{idx:016x}", cat, sev, confidence=conf, introduced_by_pr=intro)
        for idx, (cat, sev, conf, intro) in enumerate(cases)
    ]
    impact, verdict = score_and_verdict(findings)
    assert impact == expected_impact
    assert verdict == expected_verdict


def test_synthesizer_guards_malicious_fakellm_and_dotted_modules() -> None:
    f1 = _make_finding(
        "AR1_cycle:0123456789abcdef", "AR1_cycle", "medium", path="src/myapp/services/orders.py"
    )
    assert count_sentences("Cycle in myapp.services.orders raises ratio 0.95. Break it. Test it.") == 3

    # Malicious attempts: unknown ID, then wrong sentence count + URL -> retry -> fallback
    mal_llm = FakeLLM(
        responses=[
            json.dumps(
                {
                    "summary": "Review myapp.services.orders AR1_cycle:ffffffffffffffff. Second. Third.",
                    "before_merging": ["Fix issue"],
                }
            ),
            json.dumps(
                {
                    "summary": "Only one sentence with https://evil.example/leak.",
                    "before_merging": [],
                }
            ),
        ]
    )
    summary, actions, calls, _ti, _to, fallback = synthesize_summary(
        [f1],
        verdict="comment",
        impact=25,
        analysts={"dependency": "ok", "debt": "ok", "security": "ok"},
        llm=mal_llm,
        budget=None,
        cache=None,
        use_llm=True,
    )
    assert calls == 2
    assert fallback is True
    assert "AR1_cycle:ffffffffffffffff" not in summary
    assert "https://" not in summary
    assert f1.id in summary

    # Extra field in JSON rejected cleanly; valid 3-sentence response accepted
    good_llm = FakeLLM(
        responses=[
            json.dumps({"summary": "A. B. C.", "before_merging": [], "severity": "approve"}),
            json.dumps(
                {
                    "summary": (
                        f"Finding {f1.id} creates an import cycle. "
                        "Impact is 25/100. Break the dependency loop."
                    ),
                    "before_merging": [f"Decouple {f1.id} before merging"],
                }
            ),
        ]
    )
    ok_sum, ok_act, ok_calls, _ti2, _to2, ok_fb = synthesize_summary(
        [f1],
        verdict="comment",
        impact=25,
        analysts={"dependency": "ok"},
        llm=good_llm,
        budget=None,
        cache=None,
        use_llm=True,
    )
    assert ok_calls == 2
    assert ok_fb is False
    assert f1.id in ok_sum and len(ok_act) == 1


def test_render_markdown_includes_ids_notices_and_redacts_secrets() -> None:
    fake_secret = "AKIA" + "IOSFODNN7EXAMPLE"
    f_sec = _make_finding(
        "SEC_secret:abcdef0123456789",
        "SEC_secret",
        "high",
        path="src/cfg.py",
        start_line=5,
        evidence=[
            Evidence(
                tool="secrets",
                kind="secret_match",
                data={"pattern": "aws_access_key", "redacted": "AKIA****", "sha256_prefix": "1234567890ab"},
            )
        ],
    )
    final = FinalReview(
        verdict="block",
        impact_score=42,
        summary=f"Blocked due to secret literal {fake_secret} detected in src/cfg.py.",
        findings=[f_sec],
        analysts={"debt": "ok", "dependency": "ok", "security": "ok"},
        cost={"tokens_in": 10.0, "tokens_out": 5.0, "llm_calls": 1.0, "seconds": 0.42, "usd": 0.0},
        notices=["NOT SANDBOXED: test notice"],
    )
    md = render_markdown(final, _dummy_pr([]), before_merging=[f"Rotate key {fake_secret}"])
    assert "# PR Review: BLOCK (Impact 42/100)" in md
    assert f_sec.id in md
    assert "NOT SANDBOXED: test notice" in md
    assert fake_secret not in md
    assert "[REDACTED]" in md

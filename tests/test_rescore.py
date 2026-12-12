"""Rescoring reproducibility (Phase 7c): compact committed runs reproduce eval/results exactly."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from eval.export_runs import compact_finding  # noqa: E402
from eval.rescore import DEFAULT_RESULTS_DIR, DEFAULT_RUNS_DIR, headline, rescore  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (ROOT / DEFAULT_RUNS_DIR).is_dir(), reason="compact runs not exported (eval/results/runs)"
)


def _committed(run_id: str) -> dict[str, object]:
    path = ROOT / DEFAULT_RESULTS_DIR / f"{run_id}.json"
    return json.loads(path.read_text(encoding="utf-8"))["summary"]  # type: ignore[no-any-return]


def test_rescore_final_reproduces_committed_test_numbers_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(ROOT)
    result = rescore(final=True, quiet=True)

    assert sorted(result["summaries"]) == sorted(
        ["b1_tools_only_test", "a1_no_verify_test", "a2_no_triage_test", "b3_full_test", "b0_diff_llm_test"]
    )
    for run_id, summary in result["summaries"].items():
        committed = _committed(run_id)
        # Headline numbers of the README table, then the whole summary (CIs, per-type, cost).
        assert headline(summary) == headline(committed), run_id
        assert summary == committed, run_id

    final_path = ROOT / DEFAULT_RESULTS_DIR / "final_summary.json"
    final_summary = json.loads(final_path.read_text(encoding="utf-8"))
    assert result["paired"] == final_summary["paired"]
    assert headline(result["summaries"]["b3_full_test"])["micro.f1"] == 0.9655


def test_compact_finding_drops_snippets_and_prose() -> None:
    raw = {
        "id": "SEC_sast:abc",
        "category": "SEC_sast",
        "severity": "high",
        "title": "SQL injection",
        "explanation": "long prose",
        "location": {"path": "src/a.py", "start_line": 3, "end_line": 3, "extra": 1},
        "evidence": [
            {"tool": "semgrep", "kind": "rule_match", "data": {"rule_id": "r1", "snippet": "query = ..."}},
        ],
    }
    out = compact_finding(raw)
    assert out["location"] == {"path": "src/a.py", "start_line": 3, "end_line": 3}
    assert out["evidence"] == [{"tool": "semgrep", "kind": "rule_match", "data": {"rule_id": "r1"}}]
    assert "explanation" not in out and "title" not in out
    assert out["introduced_by_pr"] is True

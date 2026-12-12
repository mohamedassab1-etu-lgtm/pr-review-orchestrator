"""Guard: the web demo's expected toy verdicts must match the frozen 13-branch test table."""

from __future__ import annotations

# Design note: we import the frozen table instead of copying it, so the web catalog
# (shown as the "expects ..." chip in the Review page) can never drift from the
# verdicts the real pipeline is tested against. `tests/` is on sys.path, the same way
# test_workflow.py itself imports `fixtures.toy_repo`.
from test_workflow import _EXPECTED_13_BRANCH_VERDICTS

from prreview.web.scenarios import _TOY_EXPECTED_VERDICTS


def test_toy_expected_verdicts_match_frozen_workflow_table() -> None:
    assert set(_TOY_EXPECTED_VERDICTS) == set(_EXPECTED_13_BRANCH_VERDICTS)
    for branch, verdict in sorted(_TOY_EXPECTED_VERDICTS.items()):
        expected_verdict, _expected_categories = _EXPECTED_13_BRANCH_VERDICTS[branch]
        assert verdict == expected_verdict, branch

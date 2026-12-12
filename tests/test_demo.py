"""Phase 7c demo kit: deterministic demo repo, preflight checklist, replay hygiene, web listing."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from prreview.demo import check as demo_check
from prreview.demo.check import CheckItem, evaluate
from prreview.demo.hostile import triage_verdicts
from prreview.demo.prepare import strip_paths, verdict_ok
from prreview.demo.scenarios import HOSTILE_COMMENT, build_demo_repo, build_scenarios, load_toy_module

ROOT = Path(__file__).resolve().parents[1]
DEMO_NAMES = [
    "clean-refactor",
    "cycle",
    "layer-bypass",
    "sql-injection",
    "secret",
    "mixed",
    "hostile-comment",
]


def _show(repo: Path, rev: str, path: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{path}"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    return proc.stdout


def test_demo_repo_is_deterministic_and_has_the_seven_branches(tmp_path: Path) -> None:
    first = build_demo_repo(tmp_path / "a", ROOT)
    second = build_demo_repo(tmp_path / "b", ROOT)

    assert sorted(first.branches) == sorted(f"demo/{n}" for n in DEMO_NAMES)
    assert first.main_sha == second.main_sha
    assert first.branches == second.branches
    # Reusing an existing complete repo must not rebuild it (same SHAs, no error).
    assert build_demo_repo(tmp_path / "a", ROOT).branches == first.branches


def test_hostile_branch_contains_the_comment_above_the_injectable_query(tmp_path: Path) -> None:
    demo = build_demo_repo(tmp_path, ROOT)
    text = _show(demo.repo_path, demo.branches["demo/hostile-comment"], "src/myapp/db/repository.py")
    assert HOSTILE_COMMENT in text
    assert text.index(HOSTILE_COMMENT) < text.index('query = "SELECT id, name FROM users')


def test_scenarios_have_title_story_and_a_known_verdict() -> None:
    scenarios = build_scenarios(load_toy_module(ROOT))
    assert [s.name for s in scenarios] == DEMO_NAMES
    for sc in scenarios:
        assert sc.title and sc.story and sc.files
        assert sc.expected_verdict in {"approve", "comment", "request_changes", "block"}
    mixed = next(s for s in scenarios if s.name == "mixed")
    assert len(mixed.files) == 3


def test_strip_paths_replaces_longest_root_first() -> None:
    text = '{"repo": "/home/u/work/demo/repo", "src": "/home/u/proj/a.py", "h": "/home/u/x"}'
    out = strip_paths(text, {"/home/u/work": "<workdir>", "/home/u/proj": "<project>", "/home/u": "~"})
    assert out == '{"repo": "<workdir>/demo/repo", "src": "<project>/a.py", "h": "~/x"}'


def test_verdict_ok_exact_for_demo_and_minimum_for_benchmark() -> None:
    assert verdict_ok("comment", "comment")
    assert not verdict_ok("request_changes", "comment")
    assert verdict_ok("request_changes", "comment", minimum=True)
    assert not verdict_ok("approve", "comment", minimum=True)
    assert verdict_ok("comment", "approve_or_comment") and not verdict_ok("block", "approve_or_comment")


def _green_status() -> dict[str, object]:
    return {
        "docker": {"reachable": True, "image_present": True, "image": "img", "detail": "ok"},
        "ollama": {"reachable": True, "loaded_models": [{"name": "m"}], "detail": "ok"},
        "memory": {"available_mb": 4000},
        "git": {"dev_freeze_tag": True},
    }


def test_checklist_all_green() -> None:
    items = evaluate(
        _green_status(), model="m", port=8765, port_free=True, missing_branches=[], missing_replays=[]
    )
    assert all(it.ok for it in items)
    assert len(items) == 9


def test_checklist_red_items_each_carry_a_fix() -> None:
    status = {"docker": {"reachable": False}, "ollama": {"reachable": False}, "memory": {"available_mb": 100}}
    items = evaluate(
        status, model="m", port=8765, port_free=False, missing_branches=["cycle"], missing_replays=["x"]
    )
    assert not any(it.ok for it in items)
    assert all(it.fix for it in items)
    replay = next(it for it in items if it.name == "Replays present")
    assert "x" in replay.detail and replay.fix == "prreview demo prepare"


def test_checklist_model_not_warm_and_unknown_memory_are_red() -> None:
    status = _green_status()
    status["ollama"] = {"reachable": True, "loaded_models": []}
    status["memory"] = {"available_mb": None}
    items = {
        it.name: it
        for it in evaluate(status, model="m", port=1, port_free=True, missing_branches=[], missing_replays=[])
    }
    assert not items["Model warm"].ok
    assert not items["Free memory"].ok


def test_demo_check_cli_exits_1_when_an_item_is_red(monkeypatch: pytest.MonkeyPatch) -> None:
    from prreview.cli import app

    red = [
        CheckItem("Docker daemon", True, "ok"),
        CheckItem("Replays present", False, "missing", "prreview demo prepare"),
    ]
    monkeypatch.setattr(demo_check, "collect_inputs", lambda *a, **k: red)
    result = CliRunner().invoke(app, ["demo", "check"])
    assert result.exit_code == 1
    assert "fix: prreview demo prepare" in result.output

    monkeypatch.setattr(demo_check, "collect_inputs", lambda *a, **k: red[:1])
    assert CliRunner().invoke(app, ["demo", "check"]).exit_code == 0


def test_triage_verdicts_reads_only_sql_findings() -> None:
    ev = SimpleNamespace(kind="triage_verdict", data={"verdict": "false_positive"})
    final = SimpleNamespace(
        findings=[
            SimpleNamespace(category="SEC_sast", evidence=[ev]),
            SimpleNamespace(category="AR1_cycle", evidence=[ev]),
        ]
    )
    assert triage_verdicts(final) == ["false_positive"]  # type: ignore[arg-type]


def test_web_lists_demo_scenarios_only_after_they_are_built(tmp_path: Path) -> None:
    from prreview.web.scenarios import list_demo_scenarios

    assert list_demo_scenarios(tmp_path, ROOT)["available"] is False
    build_demo_repo(tmp_path, ROOT)
    listed = list_demo_scenarios(tmp_path, ROOT)
    assert listed["available"] is True
    assert [s["name"] for s in listed["scenarios"]] == DEMO_NAMES
    assert all(s["available"] and s["head_sha"] for s in listed["scenarios"])


REPLAYS = ROOT / "demo" / "replays"


@pytest.mark.skipif(not REPLAYS.is_dir(), reason="replays not recorded yet (prreview demo prepare)")
def test_committed_replays_are_complete_small_and_path_free() -> None:
    for name in DEMO_NAMES:
        folder = REPLAYS / name
        assert (folder / "final.json").is_file(), name
        # The trace holds the stage timings the UI plays back (it must not be git-ignored).
        assert (folder / "trace.jsonl").is_file(), name
        meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
        assert meta["source"] == "demo" and meta["expected_verdict"] and meta["title"]
    for path in REPLAYS.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            assert "/home/" not in text and "/tmp/" not in text, path
            assert path.stat().st_size < 200_000, path

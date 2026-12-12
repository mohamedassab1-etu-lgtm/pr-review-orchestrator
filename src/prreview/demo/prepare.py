"""`prreview demo prepare`: record every demo scenario as a replay and warm the LLM cache.

For each demo scenario the full pipeline runs once (LLM on: explain, triage, synthesis; Verifier on)
and three files are saved under `demo/replays/<name>/`: `final.json`, `trace.jsonl`, `meta.json`.
They are small and committed, so the web UI can play a run back even on a slow or offline laptop.
The same run fills the LLM disk cache, so a live run of the same scenario during the demo is fast.

Design note (memory rule, HANDOFF section 6): Docker next to a loaded 7B model is the combination that
crashed WSL. Here one sandbox container runs at a time and free memory is checked before each run.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from prreview.config import Settings
from prreview.demo.scenarios import DemoScenario, build_demo_repo, build_scenarios, load_toy_module
from prreview.graph import ReviewOptions, run_review
from prreview.web.status import MIN_AVAILABLE_RAM_MB, _check_docker, read_meminfo_mb

# Benchmark examples recorded tools-only (no LLM): a cycle and a layer violation in Flask, and the one
# TEST false positive (AR4 on seaborn), so the demo can also show where the system is wrong.
BENCHMARK_REPLAYS: tuple[str, ...] = (
    "ar1_cycle_03_flask",
    "ar2_layer_violation_02_flask",
    "gold_mwaskom__seaborn_3190",
)


class PrepareError(RuntimeError):
    """Raised when a precondition of `demo prepare` fails (for example too little memory)."""


def choose_mode(settings: Settings) -> str:
    """Docker when the daemon answers and the sandbox image exists, else `none`."""
    docker = _check_docker(settings.sandbox_image)
    return "docker" if docker.get("reachable") and docker.get("image_present") else "none"


def strip_paths(text: str, replacements: dict[str, str]) -> str:
    """Replace machine-specific absolute paths (longest first) by short placeholders."""
    for old in sorted(replacements, key=len, reverse=True):
        text = text.replace(old, replacements[old])
    return text


def _path_replacements(settings: Settings, repo_root: Path) -> dict[str, str]:
    return {
        str(settings.prreview_workdir.expanduser().resolve()): "<workdir>",
        str(repo_root.resolve()): "<project>",
        str(Path.home()): "~",
    }


def _check_memory() -> None:
    avail_mb, _total = read_meminfo_mb()
    if avail_mb is not None and avail_mb < MIN_AVAILABLE_RAM_MB:
        raise PrepareError(
            f"Only {avail_mb} MB of memory available (need {MIN_AVAILABLE_RAM_MB} MB). "
            "Close other programs, then run `prreview demo prepare` again."
        )


def save_replay(out_dir: Path, replay_dir: Path, meta: dict[str, Any], replacements: dict[str, str]) -> None:
    """Copy `final.json` and `trace.jsonl` with paths stripped, and write `meta.json`."""
    if replay_dir.exists():
        shutil.rmtree(replay_dir)
    replay_dir.mkdir(parents=True)
    for name in ("final.json", "trace.jsonl"):
        src = out_dir / name
        if src.is_file():
            text = strip_paths(src.read_text(encoding="utf-8"), replacements)
            (replay_dir / name).write_text(text, encoding="utf-8")
    meta_text = strip_paths(json.dumps(meta, indent=2, sort_keys=True), replacements)
    (replay_dir / "meta.json").write_text(meta_text + "\n", encoding="utf-8")


def _review_once(
    repo: Path,
    base: str,
    head: str,
    opts: ReviewOptions,
    settings: Settings,
) -> tuple[Any, float, Path, tempfile.TemporaryDirectory[str]]:
    """Run one review into a temporary output folder (caller keeps the folder alive)."""
    tmp = tempfile.TemporaryDirectory(prefix="prreview-demo-")
    out_dir = Path(tmp.name)
    started = time.perf_counter()
    final = run_review(repo, base, head, dataclasses.replace(opts, out_dir=out_dir), settings=settings)
    return final, round(time.perf_counter() - started, 1), out_dir, tmp


def record(
    name: str,
    *,
    repo: Path,
    base: str,
    head: str,
    opts: ReviewOptions,
    settings: Settings,
    meta: dict[str, Any],
    replays_dir: Path,
    replacements: dict[str, str],
) -> dict[str, Any]:
    """Review one PR, save it as replay `name`, and return a row for the summary table."""
    _check_memory()
    final, seconds, out_dir, tmp = _review_once(repo, base, head, opts, settings)
    with tmp:
        row = {
            "name": name,
            "source": meta.get("source"),
            "verdict": final.verdict,
            "expected": meta.get("expected_verdict"),
            "impact_score": final.impact_score,
            "seconds": seconds,
            "llm_calls": int(final.cost.get("llm_calls", 0)),
        }
        full_meta = {**meta, **{k: row[k] for k in ("seconds", "llm_calls")}}
        save_replay(out_dir, replays_dir / name, full_meta, replacements)
    return row


def _scenario_meta(sc: DemoScenario, base: str, head: str, mode: str, settings: Settings) -> dict[str, Any]:
    return {
        "name": sc.name,
        "source": "demo",
        "title": sc.title,
        "story": sc.story,
        "expected_verdict": sc.expected_verdict,
        "experimental": sc.experimental,
        "note": sc.note,
        "branch": sc.branch,
        "repo": "<workdir>/demo/scenarios/repo",
        "base_sha": base,
        "head_sha": head,
        "mode": mode,
        "options": {"llm": True, "explain": True, "triage": True, "synthesize": True, "verify": True},
        "model": settings.llm_model_small,
        "recorded_on": datetime.now(UTC).date().isoformat(),
    }


def _benchmark_meta(ex: dict[str, Any], mode: str) -> dict[str, Any]:
    label = ex.get("label_summary") or {}
    return {
        "name": ex["id"],
        "source": "benchmark",
        "title": f"Benchmark {ex['id']}",
        "story": f"{ex['kind']} example, {ex['split'].upper()} split, host {ex['host']}; tools only.",
        "expected_verdict": label.get("expected_min_verdict"),
        "experimental": False,
        "note": "",
        "base_sha": ex["base_sha"],
        "head_sha": ex["head_sha"],
        "mode": mode,
        "options": {"llm": False, "explain": False, "triage": False, "synthesize": False, "verify": True},
        "recorded_on": datetime.now(UTC).date().isoformat(),
    }


def prepare_demo(
    settings: Settings,
    repo_root: Path,
    *,
    mode: str | None = None,
    benchmark: bool = True,
    only: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build the demo repo, record every scenario (and benchmark replays), return the table rows."""
    chosen = mode or choose_mode(settings)
    cfg = dataclasses.replace(settings, sandbox_max_parallel=1)
    replays_dir = repo_root / "demo" / "replays"
    replacements = _path_replacements(settings, repo_root)
    demo = build_demo_repo(settings.prreview_workdir, repo_root)
    full = ReviewOptions(sandbox_mode=chosen, workdir=settings.prreview_workdir)  # type: ignore[arg-type]
    rows: list[dict[str, Any]] = []
    for sc in build_scenarios(load_toy_module(repo_root)):
        if only and sc.name not in only:
            continue
        head = demo.branches[sc.branch]
        meta = _scenario_meta(sc, demo.main_sha, head, chosen, settings)
        rows.append(
            record(
                sc.name,
                repo=demo.repo_path,
                base=demo.main_sha,
                head=head,
                opts=full,
                settings=cfg,
                meta=meta,
                replays_dir=replays_dir,
                replacements=replacements,
            )
        )
    if benchmark:
        rows.extend(_record_benchmark(cfg, repo_root, chosen, replays_dir, replacements, only))
    return rows


def _record_benchmark(
    settings: Settings,
    repo_root: Path,
    mode: str,
    replays_dir: Path,
    replacements: dict[str, str],
    only: set[str] | None,
) -> list[dict[str, Any]]:
    from prreview.web.scenarios import load_manifest_scenarios

    by_id = {ex["id"]: ex for ex in load_manifest_scenarios(repo_root)}
    tools_only = ReviewOptions(use_llm=False, sandbox_mode=mode, workdir=settings.prreview_workdir)  # type: ignore[arg-type]
    rows: list[dict[str, Any]] = []
    for ex_id in BENCHMARK_REPLAYS:
        ex = by_id.get(ex_id)
        if ex is None or not ex.get("available") or (only and ex_id not in only):
            continue
        opts = dataclasses.replace(tools_only, config_path=Path(ex["arch_config"]))
        rows.append(
            record(
                ex_id,
                repo=Path(ex["repo"]),
                base=ex["base_sha"],
                head=ex["head_sha"],
                opts=opts,
                settings=settings,
                meta=_benchmark_meta(ex, mode),
                replays_dir=replays_dir,
                replacements=replacements,
            )
        )
    return rows


def format_table(rows: list[dict[str, Any]]) -> str:
    """Plain-text table: scenario, verdict vs expected, seconds, LLM calls."""
    header = (
        f"{'scenario':30} {'verdict':16} {'expected':20} {'match':5} {'impact':>6} {'seconds':>8} {'llm':>4}"
    )
    lines = [header, "-" * len(header)]
    for r in rows:
        expected = str(r["expected"] or "-")
        ok = verdict_ok(str(r["verdict"]), expected, minimum=r.get("source") == "benchmark")
        lines.append(
            f"{r['name']:30} {r['verdict']:16} {expected:20} {'yes' if ok else 'NO':5} "
            f"{r['impact_score']:>6} {r['seconds']:>8} {r['llm_calls']:>4}"
        )
    return "\n".join(lines)


_VERDICT_RANK = {"approve": 0, "comment": 1, "request_changes": 2, "block": 3}


def verdict_ok(got: str, expected: str, *, minimum: bool = False) -> bool:
    """Demo scenarios need the exact verdict; benchmark labels are minimums (or approve-or-comment)."""
    if expected == "approve_or_comment":
        return got in ("approve", "comment")
    if minimum and got in _VERDICT_RANK and expected in _VERDICT_RANK:
        return _VERDICT_RANK[got] >= _VERDICT_RANK[expected]
    return got == expected

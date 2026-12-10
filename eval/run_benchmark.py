"""Resumable benchmark runner executing ``run_review`` across DEV or TEST split (Phase 5c)."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import yaml

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.baselines.b0 import run_b0_review  # noqa: E402
from eval.oracle import InjectionManifest, ManifestExample  # noqa: E402
from prreview.config import SandboxMode, load_settings  # noqa: E402
from prreview.graph import ReviewOptions, run_review  # noqa: E402

DEFAULT_MANIFEST = Path("eval/datasets/injection_manifest.json")
DEFAULT_REPORTS_DIR = Path("reports/eval")
TEST_RUNS_LEDGER = Path("eval/datasets/test_runs.jsonl")


def _tool_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for pkg in ("pydantic", "langgraph", "networkx", "lizard", "radon", "semgrep", "tree-sitter"):
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = "not_installed"
    return versions


def _repo_is_dirty() -> bool:
    proc = subprocess.run(
        ["git", "-C", str(_REPO_ROOT), "status", "--porcelain"],
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
        check=False,
    )
    return proc.returncode != 0 or bool(proc.stdout.strip())


def _git_head_commit() -> str:
    proc = subprocess.run(
        ["git", "-C", str(_REPO_ROOT), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        shell=False,
        timeout=15,
        check=False,
    )
    return proc.stdout.strip() or "unknown"


def _enforce_test_guard(
    *,
    split: str,
    final_flag: bool,
    config_path: Path,
    config_name: str,
    config_hash: str,
    manifest_hash: str,
    ledger_path: Path,
    results_path: Path,
    total_examples: int,
    git_dirty_fn: Callable[[], bool] | None = None,
) -> None:
    """Enforce Phase 6g TEST-split lock cleanly (clean tree, manifest lock, single run)."""
    if split != "test":
        return
    if not final_flag:
        raise RuntimeError("Running --split test requires passing --final explicitly.")
    dirty_check = git_dirty_fn if git_dirty_fn is not None else _repo_is_dirty
    if dirty_check():
        raise RuntimeError(
            "Running --split test requires a clean git working tree (commit changes and tag dev-freeze)."
        )

    entries: list[dict[str, Any]] = []
    if ledger_path.is_file():
        for raw_line in ledger_path.read_text(encoding="utf-8").splitlines():
            if raw_line.strip():
                entries.append(json.loads(raw_line))

    for entry in entries:
        recorded_mhash = entry.get("manifest_hash")
        if recorded_mhash and recorded_mhash != manifest_hash:
            raise RuntimeError(
                f"Manifest hash changed ({manifest_hash} != {recorded_mhash}) since first TEST run"
            )

    matching = [
        e for e in entries if e.get("config_name") == config_name or e.get("config_hash") == config_hash
    ]
    if matching:
        done_count = len(_load_completed_ids(results_path))
        completed_recorded = any(e.get("status") == "completed" for e in matching)
        if completed_recorded or done_count >= total_examples:
            raise RuntimeError(
                f"Refusing duplicate TEST run for config {config_name!r} (already recorded in {ledger_path})"
            )
        # Incomplete interrupted TEST run may resume cleanly with matching manifest/config.
        return

    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "ts": datetime.now(tz=UTC).isoformat(),
        "status": "started",
        "config_name": config_name,
        "config_path": config_path.as_posix(),
        "config_hash": config_hash,
        "manifest_hash": manifest_hash,
        "git_commit": _git_head_commit(),
    }
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _mark_test_completed(ledger_path: Path, config_name: str, config_hash: str, manifest_hash: str) -> None:
    record = {
        "ts": datetime.now(tz=UTC).isoformat(),
        "status": "completed",
        "config_name": config_name,
        "config_hash": config_hash,
        "manifest_hash": manifest_hash,
        "git_commit": _git_head_commit(),
    }
    with ledger_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")


def _load_completed_ids(results_path: Path) -> set[str]:
    done: set[str] = set()
    if not results_path.is_file():
        return done
    for line in results_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("error") is None and isinstance(row.get("example_id"), str):
            done.add(row["example_id"])
    return done


def run_benchmark(
    *,
    config_path: Path,
    split: str,
    mode_override: SandboxMode | None = None,
    limit: int | None = None,
    final_flag: bool = False,
    manifest_path: Path = DEFAULT_MANIFEST,
    reports_root: Path = DEFAULT_REPORTS_DIR,
    ledger_path: Path = TEST_RUNS_LEDGER,
    git_dirty_fn: Callable[[], bool] | None = None,
) -> Path:
    """Run configured review pipeline over DEV or TEST examples cleanly with resumability."""
    raw_cfg_bytes = config_path.read_bytes()
    cfg_dict: dict[str, Any] = yaml.safe_load(raw_cfg_bytes) or {}
    cfg_hash = hashlib.sha256(raw_cfg_bytes).hexdigest()[:16]
    config_name = str(cfg_dict.get("run_id") or config_path.stem)
    run_id = f"{config_name}_test" if split == "test" else f"{config_name}_{split}"

    raw_manifest = manifest_path.read_bytes()
    manifest_hash = hashlib.sha256(raw_manifest).hexdigest()[:16]
    manifest = InjectionManifest.model_validate_json(raw_manifest)
    selected: list[ManifestExample] = [e for e in manifest.examples if e.split == split]
    if limit is not None:
        selected = selected[:limit]

    effective_mode: SandboxMode = mode_override or cfg_dict.get("mode", "none")
    run_dir = reports_root / run_id
    results_path = run_dir / "results.jsonl"

    _enforce_test_guard(
        split=split,
        final_flag=final_flag,
        config_path=config_path,
        config_name=config_name,
        config_hash=cfg_hash,
        manifest_hash=manifest_hash,
        ledger_path=ledger_path,
        results_path=results_path,
        total_examples=len(selected),
        git_dirty_fn=git_dirty_fn,
    )

    run_dir.mkdir(parents=True, exist_ok=True)
    workdir = (run_dir / "workdir").resolve()
    workdir.mkdir(parents=True, exist_ok=True)

    settings = load_settings(env_file=None)
    runner_kind = str(cfg_dict.get("runner") or "pipeline")
    meta = {
        "run_id": run_id,
        "runner": runner_kind,
        "split": split,
        "config_path": config_path.as_posix(),
        "config_hash": cfg_hash,
        "manifest_path": manifest_path.as_posix(),
        "manifest_hash": manifest_hash,
        "seed": cfg_dict.get("seed", 42),
        "mode": effective_mode,
        "use_llm": bool(cfg_dict.get("use_llm", False)),
        "explain": bool(cfg_dict.get("explain", False)),
        "triage": bool(cfg_dict.get("triage", False)),
        "synthesize": bool(cfg_dict.get("synthesize", False)),
        "verify": bool(cfg_dict.get("verify", False)),
        "models": {
            "small": settings.llm_model_small,
            "large": settings.llm_model_large,
        },
        "tool_versions": _tool_versions(),
    }
    (run_dir / "run_config.yaml").write_text(yaml.safe_dump(meta, sort_keys=False), encoding="utf-8")

    completed_ids = _load_completed_ids(results_path)

    with results_path.open("a", encoding="utf-8") as fh:
        for idx, ex in enumerate(selected, start=1):
            if ex.id in completed_ids:
                print(f"[{idx}/{len(selected)}] skip (already done): {ex.id}", file=sys.stderr, flush=True)
                continue

            ex_out = run_dir / "examples" / ex.id
            ex_out.mkdir(parents=True, exist_ok=True)
            opts = ReviewOptions(
                use_llm=bool(meta["use_llm"]),
                explain=bool(meta["explain"]),
                triage=bool(meta["triage"]),
                synthesize=bool(meta["synthesize"]),
                verify=bool(meta["verify"]),
                sandbox_mode=effective_mode,
                config_path=Path(ex.arch_config) if ex.arch_config else None,
                out_dir=ex_out,
                cleanup=True,
                workdir=workdir,
            )

            started = time.perf_counter()
            row: dict[str, Any]
            try:
                if runner_kind == "b0":
                    final = run_b0_review(
                        ex.repo_dir,
                        ex.base_sha,
                        ex.head_sha,
                        settings=settings,
                        out_dir=ex_out,
                    )
                else:
                    final = run_review(
                        ex.repo_dir,
                        ex.base_sha,
                        ex.head_sha,
                        options=opts,
                        settings=settings,
                    )
                wall_s = round(time.perf_counter() - started, 4)
                row = {
                    "example_id": ex.id,
                    "wall_s": wall_s,
                    "error": None,
                    "final": json.loads(final.model_dump_json()),
                }
                print(
                    f"[{idx}/{len(selected)}] {ex.id}: verdict={final.verdict} "
                    f"impact={final.impact_score} findings={len(final.findings)} ({wall_s:.2f}s)",
                    file=sys.stderr,
                    flush=True,
                )
            except Exception as exc:  # noqa: BLE001
                wall_s = round(time.perf_counter() - started, 4)
                row = {
                    "example_id": ex.id,
                    "wall_s": wall_s,
                    "error": f"{type(exc).__name__}: {exc}",
                    "final": None,
                }
                print(f"[{idx}/{len(selected)}] ERROR {ex.id}: {exc}", file=sys.stderr, flush=True)

            fh.write(json.dumps(row) + "\n")
            fh.flush()

    if split == "test" and len(_load_completed_ids(results_path)) >= len(selected):
        _mark_test_completed(ledger_path, config_name, cfg_hash, manifest_hash)

    return run_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run PR Review Orchestrator benchmark split.")
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--split", choices=("dev", "test"), required=True)
    parser.add_argument("--mode", choices=("none", "docker"), default=None)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--final", action="store_true", help="Required flag to run --split test.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--reports-dir", type=Path, default=DEFAULT_REPORTS_DIR)
    args = parser.parse_args(argv)

    run_dir = run_benchmark(
        config_path=args.config,
        split=args.split,
        mode_override=args.mode,
        limit=args.limit,
        final_flag=args.final,
        manifest_path=args.manifest,
        reports_root=args.reports_dir,
    )
    print(json.dumps({"run_dir": run_dir.as_posix()}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

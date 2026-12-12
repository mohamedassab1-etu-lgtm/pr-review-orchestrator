"""Scenario catalog (`GET /api/scenarios`): toy demo repo + injection manifest availability."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

_TOY_BUILD_LOCK = threading.Lock()

_TOY_EXPECTED_VERDICTS: dict[str, str] = {
    "regress/ar1-cycle": "comment",
    "regress/ar2-layer-violation": "request_changes",
    "regress/ar6-bypass": "request_changes",
    "regress/ar3-coupling": "comment",
    "regress/ar4-blast-radius": "comment",
    "regress/sec-sql-injection": "request_changes",
    "regress/sec-secret": "request_changes",
    "regress/ar5-god-module": "approve",
    "regress/ar7-api-break": "approve",
    "harmless/rename-local-var": "approve",
    "harmless/reformat": "approve",
    "harmless/docstring": "approve",
    "harmless/same-layer-import": "approve",
}


def _git_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
    }


def _read_heads(repo_dir: Path) -> dict[str, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_dir), "show-ref", "--heads"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
        env=_git_env(),
    )
    if proc.returncode != 0:
        return {}
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and parts[1].startswith("refs/heads/"):
            branch = parts[1][len("refs/heads/") :]
            out[branch] = parts[0]
    return out


def ensure_toy_demo_repo(workdir: Path, repo_root: Path) -> dict[str, Any]:
    """Ensure the 13-branch toy repo exists under `<workdir>/demo/toy` (built once)."""
    toy_dest = workdir.expanduser() / "demo" / "toy"
    toy_repo = toy_dest / "repo"
    expected_path = toy_dest / "expected.json"

    with _TOY_BUILD_LOCK:
        if not ((toy_repo / ".git").exists() and expected_path.is_file()):
            tests_dir = repo_root / "tests"
            if not (tests_dir / "fixtures" / "toy_repo.py").is_file():
                return {
                    "available": False,
                    "message": "Toy generator fixture is not present",
                    "scenarios": [],
                }
            if str(tests_dir) not in sys.path:
                sys.path.insert(0, str(tests_dir))
            from fixtures.toy_repo import build_toy_repo  # type: ignore[import-not-found]

            toy_dest.mkdir(parents=True, exist_ok=True)
            build_toy_repo(toy_dest)

    heads = _read_heads(toy_repo)
    main_sha = heads.get("main", "")
    expected_raw: dict[str, Any] = {}
    try:
        loaded = json.loads(expected_path.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            expected_raw = loaded
    except (OSError, ValueError):
        expected_raw = {}

    scenarios: list[dict[str, Any]] = []
    for branch in sorted(expected_raw):
        entry = expected_raw[branch] if isinstance(expected_raw[branch], dict) else {}
        head_sha = heads.get(branch, "")
        scenarios.append(
            {
                "id": branch,
                "branch": branch,
                "repo": str(toy_repo.resolve()),
                "base_sha": main_sha,
                "head_sha": head_sha,
                "arch_config": str((toy_repo / "architecture.yaml").resolve()),
                "expected_category": entry.get("category"),
                "expected_verdict": _TOY_EXPECTED_VERDICTS.get(branch, "approve"),
                "changed_file": entry.get("changed_file"),
                "deferred_in_mvp": branch in {"regress/ar5-god-module", "regress/ar7-api-break"},
                "available": bool(main_sha and head_sha),
            }
        )

    return {
        "available": bool(scenarios),
        "repo": str(toy_repo.resolve()),
        "main_sha": main_sha,
        "scenarios": scenarios,
    }


def load_manifest_scenarios(repo_root: Path) -> list[dict[str, Any]]:
    """Read manifest examples and compute local host clone + `inj/<id>` availability."""
    manifest_path = repo_root / "eval" / "datasets" / "injection_manifest.json"
    if not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    examples = data.get("examples") if isinstance(data, dict) else None
    if not isinstance(examples, list):
        return []

    heads_cache: dict[str, dict[str, str]] = {}
    out: list[dict[str, Any]] = []
    for ex in examples:
        if not isinstance(ex, dict):
            continue
        ex_id = str(ex.get("id") or "")
        rel_repo = str(ex.get("repo_dir") or "")
        if not rel_repo or not ex_id:
            continue
        if rel_repo not in heads_cache:
            repo_path = (repo_root / rel_repo).resolve()
            heads_cache[rel_repo] = _read_heads(repo_path) if repo_path.is_dir() else {}

        branches = heads_cache[rel_repo]
        inj_branch = f"inj/{ex_id}"
        kind = str(ex.get("kind") or "")
        head_sha = str(ex.get("head_sha") or "")
        is_avail = inj_branch in branches or (kind == "gold_pr" and head_sha in set(branches.values()))

        repo_resolved = (repo_root / rel_repo).resolve()
        arch_rel = ex.get("arch_config")
        arch_resolved = (repo_root / str(arch_rel)).resolve() if arch_rel else None
        out.append(
            {
                "id": ex_id,
                "kind": kind,
                "split": ex.get("split"),
                "host": ex.get("host_repo"),
                "repo": str(repo_resolved) if is_avail else rel_repo,
                "base_sha": ex.get("base_sha"),
                "head_sha": head_sha,
                "arch_config": str(arch_resolved) if (arch_resolved and arch_resolved.is_file()) else None,
                "label_summary": {
                    "category": ex.get("category"),
                    "file": ex.get("file"),
                    "expected_min_verdict": ex.get("expected_min_verdict"),
                    "cwe": ex.get("cwe"),
                },
                "available": is_avail,
            }
        )
    return out


def list_demo_scenarios(workdir: Path, repo_root: Path) -> dict[str, Any]:
    """Read the Phase 7c demo repo if `prreview demo prepare` built it (never builds it here)."""
    from prreview.demo.scenarios import build_scenarios, demo_root, load_toy_module

    repo = demo_root(workdir) / "repo"
    heads = _read_heads(repo) if (repo / ".git").exists() else {}
    if "main" not in heads:
        return {"available": False, "message": "Run `prreview demo prepare` to build it.", "scenarios": []}
    try:
        defs = build_scenarios(load_toy_module(repo_root))
    except (FileNotFoundError, ImportError, ValueError) as exc:
        return {"available": False, "message": str(exc), "scenarios": []}
    scenarios = [
        {
            "id": sc.branch,
            "name": sc.name,
            "branch": sc.branch,
            "title": sc.title,
            "story": sc.story,
            "note": sc.note,
            "experimental": sc.experimental,
            "repo": str(repo.resolve()),
            "base_sha": heads["main"],
            "head_sha": heads.get(sc.branch, ""),
            "arch_config": str((repo / "architecture.yaml").resolve()),
            "expected_verdict": sc.expected_verdict,
            "available": sc.branch in heads,
        }
        for sc in defs
    ]
    return {"available": True, "repo": str(repo.resolve()), "main_sha": heads["main"], "scenarios": scenarios}


def list_scenarios(workdir: Path, repo_root: Path) -> dict[str, Any]:
    """Build or read toy demo scenarios plus manifest scenarios for `GET /api/scenarios`."""
    toy = ensure_toy_demo_repo(workdir, repo_root)
    manifest = load_manifest_scenarios(repo_root)
    return {
        "demo": list_demo_scenarios(workdir, repo_root),
        "toy": toy,
        "manifest": manifest,
    }

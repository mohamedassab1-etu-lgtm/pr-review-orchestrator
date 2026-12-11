"""Tolerant read-only access to frozen Phase 6 evaluation artifacts and `/api/about`."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

from prreview.web.security import WebValidationError, safe_join_under, validate_safe_name

_STATIC_CACHE_EXPLANATION = (
    "LLM cache hit: {run_id} reused cached LLM answers from an earlier run "
    "({ref_note}), so llm_calls={calls} reflects cache hits, not 'no LLM'."
)

_NON_EMPTY_LLM_CATEGORIES = frozenset({"triage", "explain", "synthesize"})


def _read_json_tolerant(path: Path) -> Any | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_text_tolerant(path: Path) -> str | None:
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def _sanitize_public_dict(value: Any, *, repo_root: Path) -> Any:
    """Strip any accidental host absolute filesystem paths from evaluation payloads."""
    root_prefix = str(repo_root.resolve())
    if isinstance(value, dict):
        return {k: _sanitize_public_dict(v, repo_root=repo_root) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_public_dict(v, repo_root=repo_root) for v in value]
    if isinstance(value, str):
        if root_prefix and root_prefix in value:
            cleaned = value.replace(root_prefix + "/", "").replace(root_prefix, ".")
            return cleaned
        if value.startswith("/"):
            return Path(value).name
    return value


def _load_eval_configs_meta(repo_root: Path) -> dict[str, dict[str, Any]]:
    cfg_dir = repo_root / "eval" / "configs"
    out: dict[str, dict[str, Any]] = {}
    if not cfg_dir.is_dir():
        return out
    for cfg_file in sorted(cfg_dir.glob("*.yaml")):
        try:
            data = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            continue
        if not isinstance(data, dict):
            continue
        run_id = str(data.get("run_id") or cfg_file.stem)
        uses_llm_steps = bool(data.get("use_llm")) and (
            bool(data.get("triage"))
            or bool(data.get("explain"))
            or bool(data.get("synthesize"))
            or data.get("runner") == "b0"
        )
        out[run_id] = {
            "config_stem": cfg_file.stem,
            "run_id": run_id,
            "description": str(data.get("description") or ""),
            "use_llm": bool(data.get("use_llm", False)),
            "uses_llm_steps": uses_llm_steps,
            "triage": bool(data.get("triage", False)),
            "explain": bool(data.get("explain", False)),
            "synthesize": bool(data.get("synthesize", False)),
            "verify": bool(data.get("verify", False)),
            "runner": str(data.get("runner") or "pipeline"),
        }
    return out


def _base_config_name(run_id: str) -> str:
    for suffix in ("_test", "_dev"):
        if run_id.endswith(suffix):
            return run_id[: -len(suffix)]
    return run_id


def _load_ledger(repo_root: Path) -> dict[str, Any]:
    ledger_path = repo_root / "eval" / "datasets" / "test_runs.jsonl"
    if not ledger_path.is_file():
        return {
            "available": False,
            "dev_freeze_commit": None,
            "manifest_hash": None,
            "configs": {},
            "all_completed": False,
        }

    configs: dict[str, dict[str, Any]] = {}
    dev_freeze_commit: str | None = None
    manifest_hash: str | None = None
    try:
        lines = ledger_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return {
            "available": False,
            "dev_freeze_commit": None,
            "manifest_hash": None,
            "configs": {},
            "all_completed": False,
        }

    for line in lines:
        raw = line.strip()
        if not raw:
            continue
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        cfg = str(row.get("config_name") or "")
        if not cfg:
            continue
        if dev_freeze_commit is None and row.get("git_commit"):
            dev_freeze_commit = str(row["git_commit"])
        if manifest_hash is None and row.get("manifest_hash"):
            manifest_hash = str(row["manifest_hash"])

        rec = configs.setdefault(
            cfg,
            {
                "config_name": cfg,
                "status": "not_run",
                "started_ts": None,
                "completed_ts": None,
                "config_hash": row.get("config_hash"),
                "manifest_hash": row.get("manifest_hash"),
                "git_commit": row.get("git_commit"),
            },
        )
        status = str(row.get("status") or "")
        if status == "started":
            rec["status"] = "started"
            rec["started_ts"] = row.get("ts")
            rec["config_hash"] = row.get("config_hash") or rec["config_hash"]
        elif status == "completed":
            rec["status"] = "completed"
            rec["completed_ts"] = row.get("ts")
            rec["config_hash"] = row.get("config_hash") or rec["config_hash"]

    all_completed = bool(configs) and all(c["status"] == "completed" for c in configs.values())
    return {
        "available": True,
        "dev_freeze_commit": dev_freeze_commit,
        "manifest_hash": manifest_hash,
        "configs": configs,
        "all_completed": all_completed,
    }


def _trace_shows_cached_llm(repo_root: Path, run_id: str) -> bool:
    """Inspect `reports/eval/<run_id>/results.jsonl` to confirm cached LLM evidence with 0 tokens."""
    res_path = repo_root / "reports" / "eval" / run_id / "results.jsonl"
    if not res_path.is_file():
        return False
    saw_llm_evidence = False
    try:
        for line in res_path.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            row = json.loads(raw)
            final = row.get("final") if isinstance(row, dict) else None
            if not isinstance(final, dict):
                continue
            for f in final.get("findings", []):
                if not isinstance(f, dict):
                    continue
                for ev in f.get("evidence", []):
                    if isinstance(ev, dict) and ev.get("tool") == "llm":
                        saw_llm_evidence = True
                        break
            if saw_llm_evidence:
                break
    except (OSError, ValueError):
        return False
    return saw_llm_evidence


def _compute_cache_note(
    run_id: str,
    summary_entry: dict[str, Any],
    sibling_summaries: dict[str, Any],
    configs_meta: dict[str, dict[str, Any]],
    repo_root: Path,
) -> str | None:
    """Explain when an LLM-using config shows 0 (or fewer) LLM calls due to `.cache/llm` reuse."""
    base_name = _base_config_name(run_id)
    meta = configs_meta.get(base_name)
    uses_llm = bool(meta and meta.get("uses_llm_steps"))
    if not uses_llm:
        return None

    cost = summary_entry.get("cost_latency")
    if not isinstance(cost, dict):
        return None
    calls = float(cost.get("llm_calls", 0.0) or 0.0)

    # Compare against active sibling LLM pipeline configs in the same split (excluding b0 diff-only).
    split_suffix = "_test" if run_id.endswith("_test") else ("_dev" if run_id.endswith("_dev") else "")
    peer_refs: list[tuple[str, float]] = []
    for peer_id, peer_summary in sibling_summaries.items():
        if peer_id == run_id or not isinstance(peer_summary, dict):
            continue
        if split_suffix and not peer_id.endswith(split_suffix):
            continue
        peer_meta = configs_meta.get(_base_config_name(peer_id))
        if not peer_meta or not peer_meta.get("uses_llm_steps") or peer_meta.get("runner") == "b0":
            continue
        peer_calls = float((peer_summary.get("cost_latency") or {}).get("llm_calls", 0.0) or 0.0)
        if peer_calls > calls:
            peer_refs.append((peer_id, peer_calls))

    trace_cached = calls == 0.0 and _trace_shows_cached_llm(repo_root, run_id)
    if calls == 0.0 or peer_refs or trace_cached:
        if peer_refs:
            peer_id, peer_calls = sorted(peer_refs, key=lambda x: (-x[1], x[0]))[0]
            ref_note = f"{peer_id} made {int(peer_calls)} LLM call(s)"
        elif trace_cached:
            ref_note = "trace shows 0 tokens with LLM triage evidence from prior cache"
        else:
            ref_note = "b3 reused cached answers populated earlier (e.g. a1 on TEST / b3 on DEV)"
        return _STATIC_CACHE_EXPLANATION.format(
            run_id=run_id,
            ref_note=ref_note,
            calls=int(calls),
        )
    return None


def _attach_config_annotations(
    summaries: dict[str, Any],
    *,
    configs_meta: dict[str, dict[str, Any]],
    ledger: dict[str, Any],
    repo_root: Path,
) -> dict[str, Any]:
    annotated: dict[str, Any] = {}
    ledger_configs: dict[str, Any] = ledger.get("configs") or {}
    for run_id, entry in summaries.items():
        if not isinstance(entry, dict):
            continue
        base_name = _base_config_name(run_id)
        item = dict(entry)
        item["config_meta"] = configs_meta.get(base_name)
        item["cache_note"] = _compute_cache_note(run_id, entry, summaries, configs_meta, repo_root)
        if run_id.endswith("_test"):
            item["ledger"] = ledger_configs.get(base_name, {"config_name": base_name, "status": "not_run"})
        annotated[run_id] = _sanitize_public_dict(item, repo_root=repo_root)
    return annotated


def _build_dev_vs_test_rows(
    dev_summaries: dict[str, Any],
    test_summaries: dict[str, Any],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for base_cfg in ("b1_tools_only", "a1_no_verify", "a2_no_triage", "b3_full", "b0_diff_llm"):
        dev = dev_summaries.get(f"{base_cfg}_dev")
        tst = test_summaries.get(f"{base_cfg}_test")
        if not isinstance(dev, dict) and not isinstance(tst, dict):
            continue
        rows.append(
            {
                "config": base_cfg,
                "dev_micro_f1": (dev or {}).get("micro", {}).get("f1"),
                "test_micro_f1": (tst or {}).get("micro", {}).get("f1"),
                "dev_macro_f1": (dev or {}).get("macro", {}).get("f1"),
                "test_macro_f1": (tst or {}).get("macro", {}).get("f1"),
                "dev_fp_per_negative": (dev or {}).get("fp_per_negative"),
                "test_fp_per_negative": (tst or {}).get("fp_per_negative"),
                "dev_verdict_accuracy": (dev or {}).get("verdict_accuracy"),
                "test_verdict_accuracy": (tst or {}).get("verdict_accuracy"),
            }
        )
    return rows


def load_eval_final(repo_root: Path) -> dict[str, Any]:
    """Return final TEST comparison JSON + Markdown + cache notes + ledger info."""
    final_json = _read_json_tolerant(repo_root / "eval" / "results" / "final_summary.json")
    final_md = _read_text_tolerant(repo_root / "eval" / "results" / "final_summary.md")
    dev_json = _read_json_tolerant(repo_root / "eval" / "results" / "summary.json")
    ledger = _load_ledger(repo_root)
    configs_meta = _load_eval_configs_meta(repo_root)

    if not isinstance(final_json, dict):
        return {
            "available": False,
            "message": "final_summary.json is not available",
            "ledger": ledger,
        }

    raw_test_summaries = final_json.get("summaries") or {}
    raw_dev_summaries = dev_json.get("summaries") if isinstance(dev_json, dict) else {}
    test_summaries = _attach_config_annotations(
        raw_test_summaries,
        configs_meta=configs_meta,
        ledger=ledger,
        repo_root=repo_root,
    )
    dev_summaries = _attach_config_annotations(
        raw_dev_summaries or {},
        configs_meta=configs_meta,
        ledger=ledger,
        repo_root=repo_root,
    )
    return {
        "available": True,
        "summaries": test_summaries,
        "paired": _sanitize_public_dict(final_json.get("paired") or {}, repo_root=repo_root),
        "dev_vs_test": _build_dev_vs_test_rows(dev_summaries, test_summaries),
        "markdown": _sanitize_public_dict(final_md or "", repo_root=repo_root),
        "ledger": ledger,
    }


def load_eval_summary(repo_root: Path) -> dict[str, Any]:
    """Return overall evaluation summary (TEST final + DEV tuned + ledger + stress availability)."""
    final_payload = load_eval_final(repo_root)
    dev_json = _read_json_tolerant(repo_root / "eval" / "results" / "summary.json")
    stress_json = _read_json_tolerant(repo_root / "eval" / "results" / "verifier_stress.json")
    configs_meta = _load_eval_configs_meta(repo_root)
    ledger = final_payload.get("ledger") or _load_ledger(repo_root)

    if not final_payload.get("available") and not isinstance(dev_json, dict):
        return {
            "available": False,
            "message": "No evaluation summary files found under eval/results/",
            "ledger": ledger,
        }

    dev_summaries = (
        _attach_config_annotations(
            dev_json.get("summaries") or {},
            configs_meta=configs_meta,
            ledger=ledger,
            repo_root=repo_root,
        )
        if isinstance(dev_json, dict)
        else {}
    )
    return {
        "available": True,
        "test_available": bool(final_payload.get("available")),
        "dev_available": bool(isinstance(dev_json, dict)),
        "test_summaries": final_payload.get("summaries", {}),
        "dev_summaries": dev_summaries,
        "paired": final_payload.get("paired", {}),
        "dev_vs_test": final_payload.get("dev_vs_test", []),
        "ledger": ledger,
        "stress_overall": (
            _sanitize_public_dict(stress_json.get("overall"), repo_root=repo_root)
            if isinstance(stress_json, dict)
            else None
        ),
    }


def list_eval_runs(repo_root: Path) -> dict[str, Any]:
    """List individual per-config JSON result files (TEST and DEV) with ledger and cache notes."""
    res_dir = repo_root / "eval" / "results"
    if not res_dir.is_dir():
        return {"available": False, "message": "eval/results directory does not exist", "runs": []}

    ledger = _load_ledger(repo_root)
    configs_meta = _load_eval_configs_meta(repo_root)
    raw_by_id: dict[str, dict[str, Any]] = {}
    for p in sorted(res_dir.glob("*.json")):
        if p.stem in {"summary", "final_summary", "verifier_stress"}:
            continue
        data = _read_json_tolerant(p)
        if isinstance(data, dict) and isinstance(data.get("summary"), dict):
            raw_by_id[p.stem] = data["summary"]

    annotated = _attach_config_annotations(
        raw_by_id,
        configs_meta=configs_meta,
        ledger=ledger,
        repo_root=repo_root,
    )
    runs: list[dict[str, Any]] = []
    for run_id, summary in annotated.items():
        split = "test" if run_id.endswith("_test") else ("dev" if run_id.endswith("_dev") else "unknown")
        runs.append(
            {
                "run_id": run_id,
                "split": split,
                "config_name": _base_config_name(run_id),
                "summary": summary,
                "has_markdown": (res_dir / f"{run_id}.md").is_file(),
            }
        )
    return {"available": True, "runs": runs, "ledger": ledger}


def load_eval_run_detail(repo_root: Path, run_id: str) -> dict[str, Any]:
    """Load one evaluation config JSON + Markdown report safely without exposing paths."""
    safe_id = validate_safe_name(run_id, label="eval run id")
    if safe_id in {"summary", "final_summary", "verifier_stress"}:
        raise WebValidationError(f"Unknown eval run id {safe_id!r}", status_code=404)
    res_dir = repo_root / "eval" / "results"
    json_path = safe_join_under(res_dir, f"{safe_id}.json")
    md_path = safe_join_under(res_dir, f"{safe_id}.md")

    data = _read_json_tolerant(json_path)
    if not isinstance(data, dict):
        raise WebValidationError(f"Eval run {safe_id!r} not found", status_code=404)

    ledger = _load_ledger(repo_root)
    configs_meta = _load_eval_configs_meta(repo_root)
    all_runs = list_eval_runs(repo_root).get("runs", [])
    sibling_map = {r["run_id"]: r["summary"] for r in all_runs if isinstance(r, dict)}
    raw_summary = data.get("summary")
    summary: dict[str, Any] = raw_summary if isinstance(raw_summary, dict) else {}
    cache_note = _compute_cache_note(safe_id, summary, sibling_map, configs_meta, repo_root)
    base_name = _base_config_name(safe_id)
    md_text = _read_text_tolerant(md_path) or ""

    return {
        "available": True,
        "run_id": safe_id,
        "config_name": base_name,
        "split": "test" if safe_id.endswith("_test") else ("dev" if safe_id.endswith("_dev") else "unknown"),
        "config_meta": configs_meta.get(base_name),
        "cache_note": cache_note,
        "ledger": (ledger.get("configs") or {}).get(base_name) if safe_id.endswith("_test") else None,
        "summary": _sanitize_public_dict(summary, repo_root=repo_root),
        "errors": _sanitize_public_dict(data.get("errors") or {}, repo_root=repo_root),
        "markdown": _sanitize_public_dict(md_text, repo_root=repo_root),
    }


def load_eval_stress(repo_root: Path) -> dict[str, Any]:
    """Load the deterministic Verifier tamper stress test results."""
    json_path = repo_root / "eval" / "results" / "verifier_stress.json"
    md_path = repo_root / "eval" / "results" / "verifier_stress.md"
    data = _read_json_tolerant(json_path)
    if not isinstance(data, dict):
        return {
            "available": False,
            "message": "verifier_stress.json is not available",
        }
    cleaned = _sanitize_public_dict(data, repo_root=repo_root)
    cleaned["available"] = True
    cleaned["markdown"] = _sanitize_public_dict(_read_text_tolerant(md_path) or "", repo_root=repo_root)
    return cleaned


def load_eval_manifest(
    repo_root: Path,
    *,
    kind: str | None = None,
    split: str | None = None,
    host: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> dict[str, Any]:
    """Return paged, filtered manifest examples without exposing absolute paths."""
    manifest_path = repo_root / "eval" / "datasets" / "injection_manifest.json"
    data = _read_json_tolerant(manifest_path)
    if not isinstance(data, dict) or not isinstance(data.get("examples"), list):
        return {
            "available": False,
            "message": "injection_manifest.json is not available",
            "items": [],
            "total": 0,
            "filtered": 0,
            "page": page,
            "page_size": page_size,
        }

    examples = [e for e in data["examples"] if isinstance(e, dict)]
    kinds = sorted({str(e.get("kind")) for e in examples if e.get("kind")})
    splits = sorted({str(e.get("split")) for e in examples if e.get("split")})
    hosts = sorted({str(e.get("host_repo")) for e in examples if e.get("host_repo")})

    filtered_items = examples
    if kind:
        filtered_items = [e for e in filtered_items if str(e.get("kind") or "") == kind]
    if split:
        filtered_items = [e for e in filtered_items if str(e.get("split") or "") == split]
    if host:
        filtered_items = [e for e in filtered_items if str(e.get("host_repo") or "") == host]

    safe_page = max(1, page)
    safe_size = max(1, min(page_size, 100))
    start = (safe_page - 1) * safe_size
    page_slice = filtered_items[start : start + safe_size]

    public_items = []
    for ex in page_slice:
        item = _sanitize_public_dict(ex, repo_root=repo_root)
        item.pop("repo_dir", None)
        public_items.append(item)

    return {
        "available": True,
        "version": data.get("version"),
        "seed": data.get("seed"),
        "total": len(examples),
        "filtered": len(filtered_items),
        "page": safe_page,
        "page_size": safe_size,
        "facets": {"kinds": kinds, "splits": splits, "hosts": hosts},
        "items": public_items,
    }


def load_about_payload(repo_root: Path) -> dict[str, Any]:
    """Read high-level invariants and deferred items from `DECISIONS.md` and `docs/ROADMAP.md`."""
    invariants: list[str] = []
    decisions_path = repo_root / "DECISIONS.md"
    if decisions_path.is_file():
        in_section = False
        for line in decisions_path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## Design invariants"):
                in_section = True
                continue
            if in_section and line.startswith("## "):
                break
            if in_section and re.match(r"^\d+\.\s+", line):
                invariants.append(re.sub(r"^\d+\.\s+", "", line).strip())

    deferred: list[str] = []
    roadmap_path = repo_root / "docs" / "ROADMAP.md"
    if roadmap_path.is_file():
        text = roadmap_path.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("Deferred (listed as future work"):
                raw_items = line.split(":", 1)[1] if ":" in line else line
                deferred = [part.strip().rstrip(".") for part in raw_items.split(",") if part.strip()]
                break

    return {
        "name": "PR Review Orchestrator",
        "language_scope": "Python only (MVP); non-Python files skipped with notice",
        "orchestration": (
            "Fixed LangGraph: ingest -> plan -> dependency | debt | security "
            "-> join -> enrich -> verify -> synthesize"
        ),
        "invariants": invariants,
        "deferred": deferred,
    }

"""Pre-recorded demo replay reader (`GET /api/replays`, `GET /api/replays/{name}`)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from prreview.web.security import WebValidationError, safe_join_under, validate_safe_name


def _read_json_file(path: Path) -> Any | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_trace_lines(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    records: list[dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            raw = line.strip()
            if not raw:
                continue
            item = json.loads(raw)
            if isinstance(item, dict):
                records.append(item)
    except (OSError, ValueError):
        return records
    return records


def list_replays(replays_dir: Path) -> dict[str, Any]:
    """List valid replay subdirectories under `demo/replays/` (empty list if none)."""
    if not replays_dir.is_dir():
        return {"available": True, "replays": []}

    items: list[dict[str, Any]] = []
    for entry in sorted(replays_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_dir() or entry.name.startswith("."):
            continue
        try:
            name = validate_safe_name(entry.name, label="replay name")
        except WebValidationError:
            continue
        meta = _read_json_file(entry / "meta.json")
        final = _read_json_file(entry / "final.json")
        if meta is None and final is None:
            continue
        items.append(
            {
                "name": name,
                "meta": meta if isinstance(meta, dict) else {},
                "verdict": final.get("verdict") if isinstance(final, dict) else None,
                "impact_score": final.get("impact_score") if isinstance(final, dict) else None,
                "findings_count": len(final.get("findings", [])) if isinstance(final, dict) else 0,
                "has_trace": (entry / "trace.jsonl").is_file(),
            }
        )
    return {"available": True, "replays": items}


def load_replay(replays_dir: Path, name: str) -> dict[str, Any]:
    """Read one replay (`meta.json`, `final.json`, `trace.jsonl`) safely."""
    safe_name = validate_safe_name(name, label="replay name")
    target_dir = safe_join_under(replays_dir, safe_name)
    if not target_dir.is_dir():
        raise WebValidationError(f"Replay {safe_name!r} not found", status_code=404)

    meta = _read_json_file(safe_join_under(target_dir, "meta.json"))
    final = _read_json_file(safe_join_under(target_dir, "final.json"))
    trace = _read_trace_lines(safe_join_under(target_dir, "trace.jsonl"))
    if meta is None and final is None:
        raise WebValidationError(f"Replay {safe_name!r} has no readable artifacts", status_code=404)

    return {
        "name": safe_name,
        "meta": meta if isinstance(meta, dict) else {},
        "final": final if isinstance(final, dict) else None,
        "trace": trace,
    }

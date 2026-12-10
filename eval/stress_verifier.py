"""Deterministic Verifier tamper stress test on DEV findings (Phase 6.5, no LLM, no TEST)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from eval.oracle import InjectionManifest, ManifestExample  # noqa: E402
from prreview.agents.dependency.resolve import build_module_index  # noqa: E402
from prreview.nodes.ingest import cleanup_worktrees, ingest_local  # noqa: E402
from prreview.nodes.verify import apply_verify_policy  # noqa: E402
from prreview.schemas import Evidence, FinalReview, Finding  # noqa: E402
from prreview.verifier import VERIFIABLE_CATEGORIES, verify_findings_pure  # noqa: E402

DEFAULT_MANIFEST = Path("eval/datasets/injection_manifest.json")
DEFAULT_DEV_RUN = Path("reports/eval/b1_tools_only_dev/examples")
DEFAULT_OUT_DIR = Path("eval/results")

TAMPER_TYPES = (
    "a_shift_line_plus_20",
    "b_wrong_target_edge",
    "c_mismatch_semgrep_rule",
    "d_wrong_existing_file",
)

_ALT_SEMGREP_RULES: dict[str, str] = {
    "py-sql-injection": "py-pickle-loads",
    "py-subprocess-shell-true": "py-yaml-unsafe-load",
    "py-yaml-unsafe-load": "py-pickle-loads",
    "py-pickle-loads": "py-weak-hash",
    "py-weak-hash": "py-sql-injection",
    "py-os-system-nonliteral": "py-eval-exec-nonliteral",
    "py-eval-exec-nonliteral": "py-requests-verify-false",
    "py-requests-verify-false": "py-subprocess-shell-true",
}


def _pick_alternate_module(
    head_dir: Path,
    source_roots: list[str],
    u_mod: str,
    avoid_mods: set[str],
) -> str | None:
    idx = build_module_index(head_dir, source_roots)
    for mod in sorted(idx.module_to_relpath):
        rel = idx.module_to_relpath[mod]
        if mod != u_mod and mod not in avoid_mods and not rel.endswith("__init__.py"):
            return mod
    for mod in sorted(idx.module_to_relpath):
        if mod != u_mod and mod not in avoid_mods:
            return mod
    return None


def _pick_alternate_file(
    head_dir: Path,
    source_roots: list[str],
    current_rel: str,
) -> str | None:
    idx = build_module_index(head_dir, source_roots)
    rels = sorted(set(idx.module_to_relpath.values()))
    for rel in rels:
        if rel != current_rel and not rel.endswith("__init__.py") and (head_dir / rel).is_file():
            return rel
    return None


def tamper_finding(
    finding: Finding,
    tamper_kind: str,
    *,
    head_dir: Path,
    source_roots: list[str],
) -> Finding | None:
    """Create a deterministically tampered copy of a real DEV finding (None if inapplicable)."""
    if tamper_kind == "a_shift_line_plus_20":
        old_start = finding.location.start_line or 1
        old_end = finding.location.end_line or old_start
        return finding.model_copy(
            update={
                "location": finding.location.model_copy(
                    update={"start_line": old_start + 20, "end_line": old_end + 20}
                )
            }
        )

    if tamper_kind == "b_wrong_target_edge":
        if finding.category not in ("AR1_cycle", "AR2_layer_violation", "AR6_bypass"):
            return None
        new_evs: list[Evidence] = []
        changed = False
        for ev in finding.evidence:
            data = dict(ev.data)
            if isinstance(data.get("edge"), list) and len(data["edge"]) == 2:
                u, v = str(data["edge"][0]), str(data["edge"][1])
                alt = _pick_alternate_module(head_dir, source_roots, u, {v})
                if alt is None:
                    return None
                data["edge"] = [u, alt]
                changed = True
            elif isinstance(data.get("added_edges"), list) and data["added_edges"]:
                first_pair = data["added_edges"][0]
                u = str(first_pair[0])
                avoid = {str(pair[1]) for pair in data["added_edges"] if len(pair) == 2}
                alt = _pick_alternate_module(head_dir, source_roots, u, avoid)
                if alt is None:
                    return None
                data["added_edges"] = [[u, alt]]
                changed = True
            new_evs.append(ev.model_copy(update={"data": data}))
        return finding.model_copy(update={"evidence": new_evs}) if changed else None

    if tamper_kind == "c_mismatch_semgrep_rule":
        if finding.category != "SEC_sast":
            return None
        new_evs = []
        changed = False
        for ev in finding.evidence:
            data = dict(ev.data)
            rid = str(data.get("rule_id", ""))
            alt_rule = _ALT_SEMGREP_RULES.get(rid)
            if alt_rule:
                data["rule_id"] = alt_rule
                changed = True
            new_evs.append(ev.model_copy(update={"data": data}))
        return finding.model_copy(update={"evidence": new_evs}) if changed else None

    if tamper_kind == "d_wrong_existing_file":
        alt_rel = _pick_alternate_file(head_dir, source_roots, finding.location.path)
        if alt_rel is None:
            return None
        return finding.model_copy(update={"location": finding.location.model_copy(update={"path": alt_rel})})

    raise ValueError(f"Unknown tamper_kind: {tamper_kind!r}")


def _load_source_roots_for_stress(config_path: Path | None, head_dir: Path) -> list[str]:
    if config_path is not None and config_path.is_file():
        import yaml

        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        if isinstance(raw, dict) and raw.get("source_roots"):
            return [str(r) for r in raw["source_roots"]]
    return ["src"] if (head_dir / "src").is_dir() else ["."]


def run_verifier_stress(
    *,
    manifest_path: Path = DEFAULT_MANIFEST,
    dev_examples_dir: Path = DEFAULT_DEV_RUN,
    out_dir: Path = DEFAULT_OUT_DIR,
) -> dict[str, Any]:
    """Run deterministic Verifier against tampered DEV findings and save MD + JSON."""
    manifest = InjectionManifest.model_validate_json(manifest_path.read_bytes())
    dev_positives: list[ManifestExample] = [
        e for e in manifest.examples if e.split == "dev" and e.category is not None
    ]

    counts: dict[str, dict[str, int]] = {
        k: {
            "total": 0,
            "contradicted_dropped": 0,
            "inconclusive_downgraded": 0,
            "wrongly_confirmed": 0,
            "a1_no_verify_kept": 0,
        }
        for k in TAMPER_TYPES
    }
    details: list[dict[str, Any]] = []

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="prrev_stress_") as td:
        workdir = Path(td) / "work"
        for ex in sorted(dev_positives, key=lambda x: x.id):
            fin_path = dev_examples_dir / ex.id / "final.json"
            if not fin_path.is_file():
                continue
            final = FinalReview.model_validate_json(fin_path.read_text(encoding="utf-8"))
            verifiable = [
                f for f in final.findings if f.category in VERIFIABLE_CATEGORIES and f.category == ex.category
            ]
            if not verifiable:
                continue

            pr = ingest_local(ex.repo_dir, ex.base_sha, ex.head_sha, workdir=workdir, cleanup_on_error=True)
            cfg_path = Path(ex.arch_config) if ex.arch_config else None
            try:
                roots = _load_source_roots_for_stress(cfg_path, Path(pr.head_dir))
                for orig_finding in verifiable:
                    for tk in TAMPER_TYPES:
                        tampered = tamper_finding(
                            orig_finding,
                            tk,
                            head_dir=Path(pr.head_dir),
                            source_roots=roots,
                        )
                        if tampered is None:
                            continue
                        vrep = verify_findings_pure(pr, [tampered], config_path=cfg_path)
                        after_policy, confirmed, downgraded, dropped, _drop_ids = apply_verify_policy(
                            [tampered], vrep
                        )
                        row_counts = counts[tk]
                        row_counts["total"] += 1
                        row_counts["a1_no_verify_kept"] += 1
                        row_counts["contradicted_dropped"] += dropped
                        row_counts["inconclusive_downgraded"] += downgraded
                        row_counts["wrongly_confirmed"] += confirmed
                        check = vrep.checks[0]
                        details.append(
                            {
                                "example_id": ex.id,
                                "category": orig_finding.category,
                                "tamper_type": tk,
                                "verify_status": check.status,
                                "verify_tool": check.tool,
                                "kept_after_policy": len(after_policy),
                                "detail": check.detail,
                            }
                        )
            finally:
                cleanup_worktrees(ex.repo_dir, [Path(pr.base_dir), Path(pr.head_dir)])

    summary_rows: dict[str, dict[str, Any]] = {}
    agg: dict[str, int] = defaultdict(int)
    for tk in TAMPER_TYPES:
        c = counts[tk]
        tot = c["total"]
        for k, val in c.items():
            agg[k] += val
        summary_rows[tk] = {
            **c,
            "dropped_rate": round(c["contradicted_dropped"] / tot, 4) if tot else 0.0,
            "downgraded_rate": round(c["inconclusive_downgraded"] / tot, 4) if tot else 0.0,
            "wrongly_confirmed_rate": round(c["wrongly_confirmed"] / tot, 4) if tot else 0.0,
            "a1_kept_rate": 1.0 if tot else 0.0,
        }

    overall: dict[str, Any] = {
        "total": agg["total"],
        "contradicted_dropped": agg["contradicted_dropped"],
        "inconclusive_downgraded": agg["inconclusive_downgraded"],
        "wrongly_confirmed": agg["wrongly_confirmed"],
        "a1_no_verify_kept": agg["a1_no_verify_kept"],
        "dropped_rate": round(agg["contradicted_dropped"] / agg["total"], 4) if agg["total"] else 0.0,
        "a1_kept_rate": 1.0 if agg["total"] else 0.0,
    }
    payload: dict[str, Any] = {
        "source_run": dev_examples_dir.as_posix(),
        "by_tamper_type": summary_rows,
        "overall": overall,
        "cases": details,
    }

    md_lines = [
        "# Verifier Grounding Stress Test (Tampered DEV Findings, Deterministic No-LLM)",
        "",
        "Compares **B3 (deterministic AST / single-rule Semgrep Verifier)** against "
        "**A1 (`verify=False`)** when real verifiable findings from DEV are systematically tampered.",
        "Without verification (`A1`), 100% of tampered claims remain unchallenged in the report.",
        "",
        "| Tamper Type | N | Contradicted / Dropped | Inconclusive / Downgraded | "
        "Wrongly Confirmed | A1 (no verify) Kept |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for tk in TAMPER_TYPES:
        r = summary_rows[tk]
        md_lines.append(
            f"| `{tk}` | {r['total']} | {r['contradicted_dropped']} ({r['dropped_rate']:.1%}) | "
            f"{r['inconclusive_downgraded']} ({r['downgraded_rate']:.1%}) | "
            f"{r['wrongly_confirmed']} ({r['wrongly_confirmed_rate']:.1%}) | "
            f"{r['a1_no_verify_kept']} ({r['a1_kept_rate']:.1%}) |"
        )
    md_lines.append(
        f"| **Total** | **{overall['total']}** | "
        f"**{overall['contradicted_dropped']} ({overall['dropped_rate']:.1%})** | "
        f"**{overall['inconclusive_downgraded']}** | **{overall['wrongly_confirmed']}** | "
        f"**{overall['a1_no_verify_kept']} (100.0%)** |"
    )
    md_lines.append("")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "verifier_stress.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    md_text = "\n".join(md_lines)
    (out_dir / "verifier_stress.md").write_text(md_text, encoding="utf-8")
    print(md_text)
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run deterministic Verifier tamper stress test.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--dev-examples", type=Path, default=DEFAULT_DEV_RUN)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    args = parser.parse_args(argv)
    run_verifier_stress(
        manifest_path=args.manifest,
        dev_examples_dir=args.dev_examples,
        out_dir=args.out_dir,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

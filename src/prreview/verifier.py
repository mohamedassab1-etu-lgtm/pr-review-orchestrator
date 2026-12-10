"""Independent deterministic Verifier re-checks inside the analyser sandbox (Phase 5a)."""

from __future__ import annotations

import ast
import json
import os
import signal
import subprocess
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import radon.complexity
import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator

from prreview.agents.security.semgrep_runner import (
    MAX_SEMGREP_STDERR_CHARS,
    SEMGREP_PER_FILE_TIMEOUT_S,
    find_semgrep_binary,
    normalize_result_path,
    rules_dir,
)
from prreview.nodes.ingest import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import Finding, PRContext

VerifyStatus = Literal["confirmed", "contradicted", "inconclusive", "not_applicable"]

MAX_VERIFY_FINDINGS = 5
MAX_VERIFY_PAYLOAD_BYTES = 1 * 1024 * 1024
MAX_STDIN_BYTES = 2 * 1024 * 1024
RADON_COMPLEXITY_RATIO = 0.70
ABS_COMPLEXITY_FLOOR = 10.0
LINE_MATCH_TOLERANCE = 2
SEMGREP_RECHECK_TIMEOUT_S = 60

VERIFIABLE_CATEGORIES = frozenset(
    {
        "AR1_cycle",
        "AR2_layer_violation",
        "AR6_bypass",
        "SEC_sast",
        "DEBT_complexity",
    }
)

_EXCLUDED_DIRS = frozenset(
    {
        "tests",
        "test",
        "testing",
        "docs",
        "doc",
        "examples",
        "example",
        "scripts",
        "benchmarks",
        "build",
        "dist",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
    }
)


def _validate_safe_rel_path(path_str: str) -> str:
    cleaned = path_str.replace("\\", "/").strip()
    if not cleaned:
        raise ValueError("Finding path must not be empty")
    if cleaned.startswith("/") or cleaned.startswith("-"):
        raise ValueError(f"Unsafe finding path rejected: {path_str!r}")
    parts = Path(cleaned).parts
    if ".." in parts:
        raise ValueError(f"Path traversal rejected in finding path: {path_str!r}")
    return cleaned


class VerifyCheckItem(BaseModel):
    """Result of verifying a single finding using an independent tool/parser."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    status: VerifyStatus
    tool: str
    detail: str = ""


class VerifyReport(BaseModel):
    """Structured output returned by the sandbox `verify` entrypoint."""

    model_config = ConfigDict(extra="forbid")

    checks: list[VerifyCheckItem] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)


class VerifyPayload(BaseModel):
    """Validated host-to-sandbox payload containing candidate findings to re-check."""

    model_config = ConfigDict(extra="forbid")

    findings: list[Finding] = Field(default_factory=list, max_length=MAX_VERIFY_FINDINGS)

    @field_validator("findings")
    @classmethod
    def _validate_finding_paths(cls, items: list[Finding]) -> list[Finding]:
        for item in items:
            _validate_safe_rel_path(item.location.path)
        return items


class SandboxEnvelope(BaseModel):
    """Stdin envelope passed into sandbox entrypoints supporting an optional typed payload."""

    model_config = ConfigDict(extra="forbid")

    pr: PRContext
    payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class _AstImport:
    line: int
    level: int
    module: str | None
    names: tuple[str, ...]


def _read_safe_text(worktree_root: Path, rel_path: str) -> tuple[str | None, str | None]:
    try:
        safe_path = _validate_safe_rel_path(rel_path)
        resolved = safe_resolve_in_worktree(worktree_root, safe_path)
    except (ValueError, IngestError) as exc:
        return None, str(exc)

    if resolved.is_symlink() or not resolved.is_file():
        return None, f"Missing or symlink file: {rel_path}"
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            return None, f"File exceeds MAX_FILE_BYTES: {rel_path}"
        raw = resolved.read_bytes()
    except OSError as exc:
        return None, f"Read error for {rel_path}: {exc}"

    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return None, f"Binary file skipped: {rel_path}"
    return raw.decode("utf-8", errors="replace"), None


def _load_source_roots(base_dir: Path, config_path: Path | None) -> list[str]:
    cfg_candidate = (
        config_path if config_path is not None and config_path.is_file() else base_dir / "architecture.yaml"
    )
    if cfg_candidate.is_file():
        try:
            loaded = yaml.safe_load(cfg_candidate.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                roots = loaded.get("source_roots")
                if isinstance(roots, list) and all(isinstance(r, str) for r in roots) and roots:
                    return list(roots)
        except (OSError, yaml.YAMLError):
            pass
    return ["src"] if (base_dir / "src").is_dir() else ["."]


def _ast_index_modules(
    worktree_dir: Path,
    source_roots: Sequence[str],
) -> tuple[dict[str, str], dict[str, str], set[str]]:
    """Build lightweight independent module maps (`rel_path <-> module`, `package_modules`)."""
    root_resolved = worktree_dir.resolve()
    mod_to_rel: dict[str, str] = {}
    rel_to_mod: dict[str, str] = {}
    pkg_mods: set[str] = set()

    for src_root in sorted(source_roots):
        base = root_resolved if src_root in (".", "./") else (root_resolved / src_root)
        if not base.is_dir() or base.is_symlink():
            continue
        for cur_dir, dirnames, filenames in os.walk(base, followlinks=False):
            cur_p = Path(cur_dir)
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not (cur_p / d).is_symlink() and d not in _EXCLUDED_DIRS and not d.startswith(".")
            )
            for fname in sorted(filenames):
                if not fname.endswith(".py"):
                    continue
                fpath = cur_p / fname
                if fpath.is_symlink():
                    continue
                resolved = fpath.resolve()
                if not resolved.is_relative_to(root_resolved):
                    continue
                rel_wt = resolved.relative_to(root_resolved).as_posix()
                parts = resolved.relative_to(base).parts
                if parts[-1] == "__init__.py":
                    if len(parts) == 1:
                        continue
                    mod = ".".join(parts[:-1])
                    is_pkg = True
                else:
                    mod = ".".join([*parts[:-1], parts[-1][:-3]])
                    is_pkg = False
                if mod and mod not in mod_to_rel:
                    mod_to_rel[mod] = rel_wt
                    rel_to_mod[rel_wt] = mod
                    if is_pkg:
                        pkg_mods.add(mod)
    return mod_to_rel, rel_to_mod, pkg_mods


def _is_ast_type_checking(test: ast.expr) -> bool:
    if isinstance(test, ast.Name):
        return test.id == "TYPE_CHECKING"
    if isinstance(test, ast.Attribute):
        return isinstance(test.value, ast.Name) and test.value.id == "typing" and test.attr == "TYPE_CHECKING"
    return False


def _collect_ast_imports(node: ast.AST, out: list[_AstImport]) -> None:
    if isinstance(node, ast.If) and _is_ast_type_checking(node.test):
        for stmt in node.orelse:
            _collect_ast_imports(stmt, out)
        return
    if isinstance(node, ast.Import):
        for alias in node.names:
            out.append(_AstImport(line=node.lineno, level=0, module=alias.name, names=()))
        return
    if isinstance(node, ast.ImportFrom):
        out.append(
            _AstImport(
                line=node.lineno,
                level=int(node.level or 0),
                module=node.module,
                names=tuple(a.name for a in node.names if a.name != "*"),
            )
        )
        return
    for child in ast.iter_child_nodes(node):
        _collect_ast_imports(child, out)


def _longest_prefix(dotted: str, mod_to_rel: dict[str, str]) -> str | None:
    parts = [p for p in dotted.split(".") if p]
    for end in range(len(parts), 0, -1):
        cand = ".".join(parts[:end])
        if cand in mod_to_rel:
            return cand
    return None


def _resolve_ast_import(
    src_mod: str,
    imp: _AstImport,
    mod_to_rel: dict[str, str],
    pkg_mods: set[str],
) -> set[str]:
    targets: set[str] = set()
    if imp.level == 0:
        if not imp.module:
            return targets
        if imp.names:
            matched_any = False
            for name in imp.names:
                cand = f"{imp.module}.{name}"
                hit = _longest_prefix(cand, mod_to_rel)
                if hit is not None:
                    targets.add(hit)
                    matched_any = True
            if not matched_any:
                hit = _longest_prefix(imp.module, mod_to_rel)
                if hit is not None:
                    targets.add(hit)
        else:
            hit = _longest_prefix(imp.module, mod_to_rel)
            if hit is not None:
                targets.add(hit)
        return targets

    pkg_parts = src_mod.split(".") if src_mod in pkg_mods else src_mod.split(".")[:-1]
    upward = imp.level - 1
    if upward > len(pkg_parts):
        return targets
    anchor = ".".join(pkg_parts[: len(pkg_parts) - upward])
    base_mod = f"{anchor}.{imp.module}" if anchor and imp.module else (imp.module or anchor)
    if not base_mod:
        return targets
    if imp.names:
        for name in imp.names:
            hit = _longest_prefix(f"{base_mod}.{name}", mod_to_rel)
            if hit is not None:
                targets.add(hit)
        if not targets:
            hit = _longest_prefix(base_mod, mod_to_rel)
            if hit is not None:
                targets.add(hit)
    else:
        hit = _longest_prefix(base_mod, mod_to_rel)
        if hit is not None:
            targets.add(hit)
    return targets


def _extract_cited_edges(finding: Finding) -> list[tuple[str, str]]:
    edges: list[tuple[str, str]] = []
    for ev in finding.evidence:
        single = ev.data.get("edge")
        if isinstance(single, (list, tuple)) and len(single) == 2:
            edges.append((str(single[0]), str(single[1])))
        multi = ev.data.get("added_edges")
        if isinstance(multi, (list, tuple)):
            for pair in multi:
                if isinstance(pair, (list, tuple)) and len(pair) == 2:
                    edges.append((str(pair[0]), str(pair[1])))
    return edges


def _recheck_ar_edge(
    finding: Finding,
    pr: PRContext,
    *,
    base_dir: Path,
    head_dir: Path,
    base_index: tuple[dict[str, str], dict[str, str], set[str]],
    head_index: tuple[dict[str, str], dict[str, str], set[str]],
) -> VerifyCheckItem:
    cited_edges = _extract_cited_edges(finding)
    if not cited_edges:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="ast",
            detail="No edge payload in evidence",
        )

    head_text, head_err = _read_safe_text(head_dir, finding.location.path)
    if head_text is None:
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="ast", detail=head_err or ""
        )
    try:
        head_tree = ast.parse(head_text)
    except SyntaxError as exc:
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="ast", detail=f"Head syntax: {exc}"
        )

    h_mod_to_rel, h_rel_to_mod, h_pkgs = head_index
    head_src_mod = h_rel_to_mod.get(finding.location.path)
    if head_src_mod is None:
        head_src_mod = cited_edges[0][0]

    head_imports: list[_AstImport] = []
    _collect_ast_imports(head_tree, head_imports)
    cited_line = finding.location.start_line or 1

    near_targets: set[str] = set()
    for imp in head_imports:
        if abs(imp.line - cited_line) <= LINE_MATCH_TOLERANCE:
            near_targets.update(_resolve_ast_import(head_src_mod, imp, h_mod_to_rel, h_pkgs))

    matching_targets = {v for _u, v in cited_edges if v in near_targets}
    if not matching_targets:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="contradicted",
            tool="ast",
            detail=(
                f"No AST import at line {cited_line}+/-{LINE_MATCH_TOLERANCE} resolves to cited edge targets"
            ),
        )

    rename_lookup = {fd.path: fd.old_path or fd.path for fd in pr.file_details}
    base_rel = rename_lookup.get(finding.location.path, finding.location.path)
    base_text, _base_err = _read_safe_text(base_dir, base_rel)
    if base_text is not None:
        try:
            base_tree = ast.parse(base_text)
        except SyntaxError as exc:
            return VerifyCheckItem(
                finding_id=finding.id, status="inconclusive", tool="ast", detail=f"Base syntax: {exc}"
            )
        b_mod_to_rel, b_rel_to_mod, b_pkgs = base_index
        base_src_mod = b_rel_to_mod.get(base_rel, head_src_mod)
        base_imports: list[_AstImport] = []
        _collect_ast_imports(base_tree, base_imports)
        base_targets: set[str] = set()
        for imp in base_imports:
            base_targets.update(_resolve_ast_import(base_src_mod, imp, b_mod_to_rel, b_pkgs))
        if matching_targets & base_targets:
            return VerifyCheckItem(
                finding_id=finding.id,
                status="contradicted",
                tool="ast",
                detail="Cited target edge already existed in base file",
            )

    return VerifyCheckItem(
        finding_id=finding.id,
        status="confirmed",
        tool="ast",
        detail=f"AST confirmed new edge target(s): {', '.join(sorted(matching_targets))}",
    )


def _find_single_semgrep_rule(rule_id: str, rules_path: Path) -> dict[str, Any] | None:
    if not rules_path.is_dir():
        return None
    short_target = rule_id.rsplit(".", 1)[-1]
    for yml_path in sorted(rules_path.iterdir()):
        if not yml_path.is_file() or yml_path.suffix not in (".yaml", ".yml"):
            continue
        parsed = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
        if not isinstance(parsed, dict):
            continue
        for rule in parsed.get("rules") or []:
            if isinstance(rule, dict) and rule.get("id") in (rule_id, short_target):
                return rule
    return None


def _recheck_sec_sast(finding: Finding, *, head_dir: Path) -> VerifyCheckItem:
    ev_data = finding.evidence[0].data if finding.evidence else {}
    rule_id = str(ev_data.get("rule_id", ""))
    semgrep_bin = find_semgrep_binary()
    if semgrep_bin is None or not rule_id:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="semgrep",
            detail="Semgrep binary or rule_id unavailable",
        )

    rule_dict = _find_single_semgrep_rule(rule_id, rules_dir())
    if rule_dict is None:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="semgrep",
            detail=f"Vendored rule {rule_id!r} not found",
        )

    try:
        rel_clean = _validate_safe_rel_path(normalize_result_path(finding.location.path))
        resolved = safe_resolve_in_worktree(
            head_dir, f"./{rel_clean}" if rel_clean.startswith("-") else rel_clean
        )
    except (ValueError, IngestError) as exc:
        return VerifyCheckItem(finding_id=finding.id, status="inconclusive", tool="semgrep", detail=str(exc))

    if resolved.is_symlink() or not resolved.is_file():
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="semgrep", detail="Target file unavailable"
        )

    env = {
        "PATH": f"{semgrep_bin.parent}:/usr/bin:/bin",
        "HOME": "/tmp",
        "SEMGREP_SEND_METRICS": "off",
        "SEMGREP_ENABLE_VERSION_CHECK": "0",
    }

    with tempfile.TemporaryDirectory(dir="/tmp", prefix="verifier_rule_") as tmp_dir:
        rule_file = Path(tmp_dir) / "single_rule.yaml"
        rule_file.write_text(yaml.safe_dump({"rules": [rule_dict]}), encoding="utf-8")
        cmd = [
            str(semgrep_bin),
            "scan",
            "--json",
            "--quiet",
            "--metrics=off",
            "--disable-version-check",
            "--no-git-ignore",
            "--config",
            str(rule_file),
            "--timeout",
            str(SEMGREP_PER_FILE_TIMEOUT_S),
            f"./{rel_clean}",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                cwd=head_dir,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                shell=False,
                start_new_session=True,
            )
            stdout, stderr = proc.communicate(timeout=SEMGREP_RECHECK_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            return VerifyCheckItem(
                finding_id=finding.id, status="inconclusive", tool="semgrep", detail="Semgrep timed out"
            )
        except OSError as exc:
            return VerifyCheckItem(
                finding_id=finding.id, status="inconclusive", tool="semgrep", detail=f"Launch error: {exc}"
            )

    if proc.returncode not in (0, 1) and not stdout.strip():
        detail = " ".join(stderr.split())[:MAX_SEMGREP_STDERR_CHARS]
        return VerifyCheckItem(finding_id=finding.id, status="inconclusive", tool="semgrep", detail=detail)

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError:
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="semgrep", detail="Malformed Semgrep JSON"
        )

    if payload.get("errors") or (payload.get("paths") or {}).get("skipped"):
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="semgrep",
            detail="Semgrep reported scan errors or skipped targets",
        )

    cited_line = finding.location.start_line or 1
    for res in payload.get("results", []) or []:
        s_line = int((res.get("start") or {}).get("line") or 0)
        if abs(s_line - cited_line) <= LINE_MATCH_TOLERANCE:
            return VerifyCheckItem(
                finding_id=finding.id,
                status="confirmed",
                tool="semgrep",
                detail=f"Single-rule Semgrep confirmed {rule_id} at line {s_line}",
            )

    return VerifyCheckItem(
        finding_id=finding.id,
        status="contradicted",
        tool="semgrep",
        detail=f"No match for {rule_id} near line {cited_line}",
    )


def _recheck_debt_complexity(finding: Finding, *, head_dir: Path) -> VerifyCheckItem:
    ev_data = finding.evidence[0].data if finding.evidence else {}
    raw_fn = str(ev_data.get("function", ""))
    target_fn = raw_fn.split("#", 1)[0]
    cited_ccn = ev_data.get("ccn_after")
    if not target_fn or not isinstance(cited_ccn, (int, float)):
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="radon",
            detail="Missing function complexity data",
        )

    head_text, head_err = _read_safe_text(head_dir, finding.location.path)
    if head_text is None:
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="radon", detail=head_err or ""
        )

    try:
        blocks = radon.complexity.cc_visit(head_text)
    except Exception as exc:
        return VerifyCheckItem(
            finding_id=finding.id, status="inconclusive", tool="radon", detail=f"Radon: {exc}"
        )

    cited_line = finding.location.start_line or 0
    leaf_name = target_fn.rsplit("::", 1)[-1].rsplit(".", 1)[-1]
    matched_block: Any = None
    for block in blocks:
        if getattr(block, "methods", None) is not None and not hasattr(block, "classname"):
            continue
        cls_name = getattr(block, "classname", None)
        qname = f"{cls_name}::{block.name}" if cls_name else str(block.name)
        if qname == target_fn or (str(block.name) == leaf_name and abs(int(block.lineno) - cited_line) <= 3):
            matched_block = block
            break

    if matched_block is None:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="inconclusive",
            tool="radon",
            detail=f"Function {target_fn} not matched by radon",
        )

    radon_cc = float(matched_block.complexity)
    floor = max(float(ev_data.get("p90") or ABS_COMPLEXITY_FLOOR), ABS_COMPLEXITY_FLOOR)
    ratio_thresh = RADON_COMPLEXITY_RATIO * float(cited_ccn)
    if radon_cc >= ratio_thresh and radon_cc >= floor:
        return VerifyCheckItem(
            finding_id=finding.id,
            status="confirmed",
            tool="radon",
            detail=f"Radon CCN={int(radon_cc)} >= 70% of {cited_ccn} and floor {floor:.1f}",
        )
    return VerifyCheckItem(
        finding_id=finding.id,
        status="inconclusive",
        tool="radon",
        detail=f"Radon CCN={int(radon_cc)} below threshold ({ratio_thresh:.1f} / floor {floor:.1f})",
    )


def verify_findings_pure(
    pr: PRContext,
    findings: Sequence[Finding],
    *,
    config_path: Path | None = None,
) -> VerifyReport:
    """Independently re-check candidate findings using AST, single-rule Semgrep, and radon."""
    base_dir = Path(pr.base_dir)
    head_dir = Path(pr.head_dir)
    roots = _load_source_roots(base_dir, config_path)
    base_index = _ast_index_modules(base_dir, roots)
    head_index = _ast_index_modules(head_dir, roots)

    checks: list[VerifyCheckItem] = []
    for f in findings:
        if f.category in ("AR1_cycle", "AR2_layer_violation", "AR6_bypass"):
            checks.append(
                _recheck_ar_edge(
                    f,
                    pr,
                    base_dir=base_dir,
                    head_dir=head_dir,
                    base_index=base_index,
                    head_index=head_index,
                )
            )
        elif f.category == "SEC_sast":
            checks.append(_recheck_sec_sast(f, head_dir=head_dir))
        elif f.category == "DEBT_complexity":
            checks.append(_recheck_debt_complexity(f, head_dir=head_dir))
        else:
            checks.append(
                VerifyCheckItem(
                    finding_id=f.id,
                    status="not_applicable",
                    tool="none",
                    detail=f"Category {f.category} is not re-checked by verifier",
                )
            )
    return VerifyReport(checks=checks)

"""Offline vendored Semgrep execution and multiset fingerprint diffing."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from prreview.nodes.ingest import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import Evidence, Finding, Location, PRContext, Severity, make_finding_id

SEMGREP_TIMEOUT_S = 120
SEMGREP_PER_FILE_TIMEOUT_S = 30
DEFAULT_SAST_CONFIDENCE = 0.7
MAX_SEMGREP_STDERR_CHARS = 300
_APP_RULES_DIR = Path("/app/rules")

_SEVERITY_MAP: dict[str, Severity] = {
    "ERROR": "high",
    "WARNING": "medium",
    "INFO": "low",
}


@dataclass(frozen=True)
class SastMatch:
    """Normalized Semgrep finding with snippet read directly from disk."""

    rule_id: str
    canonical_path: str
    tree_rel_path: str
    start_line: int
    end_line: int
    severity: Severity
    confidence: float
    cwe: str
    message: str
    normalized_snippet: str
    snippet_sha256: str

    @property
    def fingerprint(self) -> tuple[str, str, str]:
        """Line-independent fingerprint for base-vs-head multiset diffing."""
        return (self.rule_id, self.canonical_path, self.normalized_snippet)


@dataclass(frozen=True)
class TreeScanResult:
    """Outputs of a single Semgrep invocation against one worktree."""

    matches: tuple[SastMatch, ...]
    semgrep_available: bool
    skipped_count: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class SastDiffResult:
    """Findings and metrics from double-scan + fingerprint diff across base and head."""

    findings: tuple[Finding, ...]
    rules_loaded: int
    semgrep_available: bool
    semgrep_findings_head: int
    semgrep_findings_base: int
    semgrep_skipped: int
    scan_errors: int
    errors: tuple[str, ...]


def rules_dir(
    *,
    app_rules_dir: Path = _APP_RULES_DIR,
    project_root: Path | None = None,
) -> Path:
    """Return `/app/rules` inside the sandbox image, else `<project_root>/rules`."""
    if app_rules_dir.is_dir():
        return app_rules_dir
    root = project_root if project_root is not None else Path(__file__).resolve().parents[4]
    return root / "rules"


def count_rules_in_dir(rules_path: Path) -> int:
    """Count Semgrep rules defined in YAML files inside `rules_path`."""
    if not rules_path.is_dir():
        return 0
    total = 0
    for yml_path in sorted(rules_path.iterdir()):
        if not yml_path.is_file() or yml_path.suffix not in (".yaml", ".yml"):
            continue
        parsed = yaml.safe_load(yml_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict) and isinstance(parsed.get("rules"), list):
            total += len(parsed["rules"])
    return total


def find_semgrep_binary(*, python_executable: Path | None = None) -> Path | None:
    """Locate `semgrep` next to `sys.executable` without reading env vars or PATH."""
    exe_path = python_executable if python_executable is not None else Path(sys.executable)
    candidate = exe_path.parent / "semgrep"
    if candidate.is_file() and os.access(candidate, os.X_OK):
        return candidate
    return None


def _minimal_semgrep_env(semgrep_bin: Path) -> dict[str, str]:
    # Design note: build subprocess env purely from constants (no host os.environ copied).
    return {
        "PATH": f"{semgrep_bin.parent}:/usr/bin:/bin",
        "HOME": "/tmp",
        "SEMGREP_SEND_METRICS": "off",
        "SEMGREP_ENABLE_VERSION_CHECK": "0",
    }


def normalize_result_path(raw_path: str) -> str:
    """Strip any leading `./` from Semgrep result paths before fingerprinting."""
    cleaned = raw_path.replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return PurePosixPath(cleaned).as_posix() if cleaned else ""


def _resolve_target_path(worktree_root: Path, rel_path: str) -> Path | None:
    rel = normalize_result_path(rel_path)
    if not rel or rel.startswith("/"):
        return None
    try:
        # Prefix with `./` so legitimate files starting with `-` (e.g. `--config=evil.py`)
        # still undergo traversal/escape checks via safe_resolve_in_worktree.
        resolved = safe_resolve_in_worktree(worktree_root, f"./{rel}")
    except IngestError:
        return None
    if resolved.is_symlink() or not resolved.is_file():
        return None
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            return None
        with resolved.open("rb") as fh:
            if b"\x00" in fh.read(BINARY_SNIFF_BYTES):
                return None
    except OSError:
        return None
    return resolved


def _read_snippet_lines(worktree_root: Path, rel_path: str, start_line: int, end_line: int) -> str | None:
    """Read raw source snippet `[start_line .. end_line]` from disk; never use `extra.lines`."""
    resolved = _resolve_target_path(worktree_root, rel_path)
    if resolved is None:
        return None
    try:
        lines = resolved.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    if not lines:
        return ""
    lo = max(1, start_line) - 1
    hi = min(len(lines), max(start_line, end_line))
    return "\n".join(lines[lo:hi])


def _run_semgrep_process(
    semgrep_bin: Path,
    rules_path: Path,
    tree_dir: Path,
    rel_targets: list[str],
    *,
    timeout_s: int,
) -> tuple[str | None, bool, str | None]:
    """Execute one Semgrep scan process with a dedicated session and process-group kill on timeout."""
    safe_targets = [f"./{normalize_result_path(p)}" for p in sorted(rel_targets)]
    cmd = [
        str(semgrep_bin),
        "scan",
        "--json",
        "--quiet",
        "--metrics=off",
        "--disable-version-check",
        "--no-git-ignore",
        "--config",
        str(rules_path),
        "--timeout",
        str(SEMGREP_PER_FILE_TIMEOUT_S),
        *safe_targets,
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            cwd=tree_dir,
            env=_minimal_semgrep_env(semgrep_bin),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
            start_new_session=True,
        )
    except OSError as exc:
        return None, False, f"Failed to launch semgrep: {exc}"

    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        return None, True, f"Semgrep timed out after {timeout_s}s"

    if proc.returncode not in (0, 1) and not stdout.strip():
        detail = " ".join((stderr or stdout).split())[:MAX_SEMGREP_STDERR_CHARS]
        return None, False, f"Semgrep exited with code {proc.returncode}: {detail or 'no output'}"
    return stdout, True, None


def _parse_confidence(meta: dict[str, Any]) -> float:
    raw = meta.get("confidence", DEFAULT_SAST_CONFIDENCE)
    if isinstance(raw, (int, float)):
        return max(0.0, min(1.0, float(raw)))
    if isinstance(raw, str):
        try:
            return max(0.0, min(1.0, float(raw)))
        except ValueError:
            return DEFAULT_SAST_CONFIDENCE
    return DEFAULT_SAST_CONFIDENCE


def _parse_cwe(meta: dict[str, Any]) -> str:
    raw = meta.get("cwe", "")
    if isinstance(raw, list) and raw:
        return str(raw[0])
    return str(raw)


def _scan_tree(
    *,
    tree_dir: Path,
    target_to_canonical: dict[str, str],
    semgrep_bin: Path,
    rules_path: Path,
    timeout_s: int,
) -> TreeScanResult:
    valid_targets = [
        rel for rel in sorted(target_to_canonical) if _resolve_target_path(tree_dir, rel) is not None
    ]
    if not valid_targets:
        return TreeScanResult(matches=(), semgrep_available=True, skipped_count=0, errors=())

    stdout, avail, proc_err = _run_semgrep_process(
        semgrep_bin,
        rules_path,
        tree_dir,
        valid_targets,
        timeout_s=timeout_s,
    )
    if stdout is None:
        return TreeScanResult(
            matches=(),
            semgrep_available=avail,
            skipped_count=0,
            errors=(proc_err,) if proc_err else (),
        )

    try:
        payload = json.loads(stdout)
    except json.JSONDecodeError as exc:
        return TreeScanResult(
            matches=(),
            semgrep_available=True,
            skipped_count=0,
            errors=(f"Malformed Semgrep JSON output: {exc}",),
        )

    errors: list[str] = []
    for err_item in payload.get("errors", []) or []:
        if isinstance(err_item, dict):
            msg = err_item.get("message") or err_item.get("long_msg") or err_item.get("short_msg") or err_item
        else:
            msg = err_item
        errors.append(f"Semgrep scan error: {' '.join(str(msg).split())[:MAX_SEMGREP_STDERR_CHARS]}")

    skipped_raw = (payload.get("paths") or {}).get("skipped") or []
    skipped_count = len(skipped_raw)
    for skip_item in skipped_raw:
        if isinstance(skip_item, dict):
            sp = normalize_result_path(str(skip_item.get("path", "")))
            reason = str(skip_item.get("reason", "skipped"))
            errors.append(f"Semgrep skipped {sp}: {reason}")
        else:
            errors.append(f"Semgrep skipped {normalize_result_path(str(skip_item))}")

    matches: list[SastMatch] = []
    for item in payload.get("results", []) or []:
        if not isinstance(item, dict):
            continue
        tree_rel = normalize_result_path(str(item.get("path", "")))
        canonical = target_to_canonical.get(tree_rel, tree_rel)
        start_line = int((item.get("start") or {}).get("line") or 1)
        end_line = int((item.get("end") or {}).get("line") or start_line)
        snippet = _read_snippet_lines(tree_dir, tree_rel, start_line, end_line)
        if snippet is None:
            continue
        norm_snippet = " ".join(snippet.split())
        snippet_hash = hashlib.sha256(norm_snippet.encode("utf-8")).hexdigest()

        extra = item.get("extra") or {}
        meta = extra.get("metadata") or {}
        raw_sev = str(extra.get("severity", "WARNING")).upper()
        raw_check_id = str(item.get("check_id", "unknown"))
        # Strip host/container rules path prefix so IDs match identically across docker and none.
        rule_id = raw_check_id.rsplit(".", 1)[-1]
        matches.append(
            SastMatch(
                rule_id=rule_id,
                canonical_path=canonical,
                tree_rel_path=tree_rel,
                start_line=start_line,
                end_line=end_line,
                severity=_SEVERITY_MAP.get(raw_sev, "medium"),
                confidence=_parse_confidence(meta),
                cwe=_parse_cwe(meta),
                message=str(extra.get("message", "")),
                normalized_snippet=norm_snippet,
                snippet_sha256=snippet_hash,
            )
        )

    matches.sort(key=lambda m: (m.canonical_path, m.start_line, m.end_line, m.rule_id, m.snippet_sha256))
    return TreeScanResult(
        matches=tuple(matches),
        semgrep_available=True,
        skipped_count=skipped_count,
        errors=tuple(sorted(set(errors))),
    )


def diff_sast_matches(
    base_matches: list[SastMatch] | tuple[SastMatch, ...],
    head_matches: list[SastMatch] | tuple[SastMatch, ...],
) -> list[SastMatch]:
    """Return head SAST occurrences whose `(rule_id, canonical_path, snippet)` count exceeds base."""
    base_counts = Counter(m.fingerprint for m in base_matches)
    remaining = dict(base_counts)
    ordered_head = sorted(
        head_matches,
        key=lambda m: (m.canonical_path, m.start_line, m.end_line, m.rule_id, m.snippet_sha256),
    )
    new_matches: list[SastMatch] = []
    for m in ordered_head:
        fp = m.fingerprint
        if remaining.get(fp, 0) > 0:
            remaining[fp] -= 1
            continue
        new_matches.append(m)
    return new_matches


def _to_sast_finding(match: SastMatch) -> Finding:
    location = Location(
        path=match.canonical_path,
        start_line=match.start_line,
        end_line=match.end_line,
    )
    short_rule = match.rule_id.rsplit(".", 1)[-1]
    ev_data: dict[str, Any] = {
        "rule_id": match.rule_id,
        "cwe": match.cwe,
        "severity": match.severity,
        "start_line": match.start_line,
        "end_line": match.end_line,
        "snippet_sha256": match.snippet_sha256,
        "message": match.message,
    }
    evidence = Evidence(tool="semgrep", kind="rule_match", data=ev_data)
    key_ev = {
        "rule_id": match.rule_id,
        "snippet_sha256": match.snippet_sha256,
        "start_line": match.start_line,
    }
    return Finding(
        id=make_finding_id("SEC_sast", location, key_ev),
        agent="security",
        category="SEC_sast",
        title=f"{short_rule}: {match.message}",
        severity=match.severity,
        confidence=match.confidence,
        location=location,
        evidence=[evidence],
        explanation=match.message,
        introduced_by_pr=True,
    )


def run_semgrep_double_scan(
    pr: PRContext,
    *,
    timeout_s: int = SEMGREP_TIMEOUT_S,
    rules_path: Path | None = None,
    semgrep_bin: Path | None = None,
) -> SastDiffResult:
    """Scan changed Python files in head and base with vendored rules and diff fingerprints."""
    resolved_rules = rules_path if rules_path is not None else rules_dir()
    rules_loaded = count_rules_in_dir(resolved_rules)
    resolved_bin = semgrep_bin if semgrep_bin is not None else find_semgrep_binary()

    if resolved_bin is None:
        return SastDiffResult(
            findings=(),
            rules_loaded=rules_loaded,
            semgrep_available=False,
            semgrep_findings_head=0,
            semgrep_findings_base=0,
            semgrep_skipped=0,
            scan_errors=1,
            errors=("Semgrep binary not found next to Python executable",),
        )
    if not resolved_rules.is_dir() or rules_loaded == 0:
        return SastDiffResult(
            findings=(),
            rules_loaded=rules_loaded,
            semgrep_available=True,
            semgrep_findings_head=0,
            semgrep_findings_base=0,
            semgrep_skipped=0,
            scan_errors=1,
            errors=(f"Vendored rules directory missing or empty: {resolved_rules}",),
        )

    head_targets: dict[str, str] = {}
    base_targets: dict[str, str] = {}
    for fd in pr.file_details:
        if not fd.path.endswith(".py"):
            continue
        norm_head = normalize_result_path(fd.path)
        if fd.status in ("A", "M", "R"):
            head_targets[norm_head] = norm_head
        if fd.status in ("M", "R", "D"):
            norm_base = normalize_result_path(fd.old_path or fd.path)
            base_targets[norm_base] = norm_head

    head_scan = _scan_tree(
        tree_dir=Path(pr.head_dir),
        target_to_canonical=head_targets,
        semgrep_bin=resolved_bin,
        rules_path=resolved_rules,
        timeout_s=timeout_s,
    )
    base_scan = _scan_tree(
        tree_dir=Path(pr.base_dir),
        target_to_canonical=base_targets,
        semgrep_bin=resolved_bin,
        rules_path=resolved_rules,
        timeout_s=timeout_s,
    )

    new_matches = diff_sast_matches(base_scan.matches, head_scan.matches)
    findings = tuple(_to_sast_finding(m) for m in new_matches)
    all_errors = tuple(sorted(set(head_scan.errors) | set(base_scan.errors)))
    total_skipped = head_scan.skipped_count + base_scan.skipped_count
    semgrep_avail = head_scan.semgrep_available and base_scan.semgrep_available

    return SastDiffResult(
        findings=findings,
        rules_loaded=rules_loaded,
        semgrep_available=semgrep_avail,
        semgrep_findings_head=len(head_scan.matches),
        semgrep_findings_base=len(base_scan.matches),
        semgrep_skipped=total_skipped,
        scan_errors=len(all_errors),
        errors=all_errors,
    )

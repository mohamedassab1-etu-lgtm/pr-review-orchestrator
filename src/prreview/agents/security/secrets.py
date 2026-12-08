"""Deterministic secrets detection on added lines with strict redaction."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from prreview.agents.debt.complexity import read_worktree_text_safely
from prreview.agents.security.semgrep_runner import normalize_result_path
from prreview.nodes.ingest import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import Evidence, Finding, Location, PRContext, make_finding_id

SECRET_CONFIDENCE = 0.9
MIN_SECRET_LENGTH = 16
MIN_SHANNON_ENTROPY = 3.5
SHA256_PREFIX_LEN = 12
REDACTED_PREFIX_LEN = 4

_AWS_KEY_RE = re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")
_PRIVATE_KEY_RE = re.compile(r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----")
_GENERIC_ASSIGN_RE = re.compile(
    r"(?i)\b(?:[A-Za-z0-9_]*_)?(?:api[_-]?key|apikey|secret(?:[_-]?key)?|token|"
    r"password|passwd|pwd|private[_-]?key|client[_-]?secret)\b"
    r"""\s*(?:[:=])\s*(['"])([^\r\n'"]{16,})\1"""
)
_ENV_LOOKUP_RE = re.compile(r"(?i)\bos\.(?:environ|getenv)\b")
_PLACEHOLDER_MARKERS = ("changeme", "example", "your_", "xxxx")


@dataclass(frozen=True)
class SecretHit:
    """Internal secret detection before building a redacted Finding."""

    pattern: str
    line_no: int
    value_sha256: str
    redacted: str
    length: int

    @property
    def identity(self) -> tuple[str, str]:
        """Identity used to suppress pre-existing secrets across re-indentation/edits."""
        return (self.pattern, self.value_sha256)


@dataclass(frozen=True)
class SecretsScanResult:
    """Outputs of added-lines secret scanning across a PR."""

    findings: tuple[Finding, ...]
    files_scanned: int
    skipped_files: int
    errors: tuple[str, ...]


def shannon_entropy(text: str) -> float:
    """Compute base-2 Shannon entropy (bits per character) of `text`."""
    if not text:
        return 0.0
    counts = Counter(text)
    n = len(text)
    return -sum((c / n) * math.log2(c / n) for c in counts.values())


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        return True
    if ("<" in value and ">" in value) or "${" in value:
        return True
    return False


def _extract_added_lines(base_lines: list[str], head_lines: list[str]) -> list[tuple[int, str]]:
    """Return `(1-indexed head line_no, raw_line)` using a whitespace-normalized line multiset."""
    base_counts = Counter(line.strip() for line in base_lines if line.strip())
    added: list[tuple[int, str]] = []
    for line_no, raw_line in enumerate(head_lines, start=1):
        key = raw_line.strip()
        if not key:
            continue
        if base_counts.get(key, 0) > 0:
            base_counts[key] -= 1
            continue
        added.append((line_no, raw_line))
    return added


def _redacted_repr(secret_val: str) -> str:
    return f"{secret_val[:REDACTED_PREFIX_LEN]}****"


def _scan_line_for_secrets(line_no: int, line: str) -> list[SecretHit]:
    hits: list[SecretHit] = []
    for match in _AWS_KEY_RE.finditer(line):
        # Important: placeholder filtering never applies to AWS key patterns (official example
        # keys are intentionally planted in benchmarks and toy branches).
        val = match.group(0)
        digest = hashlib.sha256(val.encode("utf-8")).hexdigest()
        hits.append(
            SecretHit(
                pattern="aws_access_key",
                line_no=line_no,
                value_sha256=digest,
                redacted=_redacted_repr(val),
                length=len(val),
            )
        )

    for match in _PRIVATE_KEY_RE.finditer(line):
        val = match.group(0)
        digest = hashlib.sha256(val.encode("utf-8")).hexdigest()
        hits.append(
            SecretHit(
                pattern="private_key_header",
                line_no=line_no,
                value_sha256=digest,
                redacted=_redacted_repr(val),
                length=len(val),
            )
        )

    if not _ENV_LOOKUP_RE.search(line):
        for match in _GENERIC_ASSIGN_RE.finditer(line):
            val = match.group(2)
            if len(val) < MIN_SECRET_LENGTH:
                continue
            if _is_placeholder(val):
                continue
            if shannon_entropy(val) < MIN_SHANNON_ENTROPY:
                continue
            digest = hashlib.sha256(val.encode("utf-8")).hexdigest()
            hits.append(
                SecretHit(
                    pattern="generic_secret",
                    line_no=line_no,
                    value_sha256=digest,
                    redacted=_redacted_repr(val),
                    length=len(val),
                )
            )
    return hits


def _read_text_allowing_dash_filename(
    worktree_root: Path, rel_path: str
) -> tuple[str | None, bool, str | None]:
    rel = normalize_result_path(rel_path)
    if not rel or rel.startswith("/"):
        return None, True, f"Unsafe relative path rejected: {rel_path!r}"
    # Try standard worktree reader for normal paths; use `./` prefix only for leading-dash names.
    if not rel.startswith("-"):
        return read_worktree_text_safely(worktree_root, rel)
    try:
        resolved = safe_resolve_in_worktree(worktree_root, f"./{rel}")
    except IngestError as exc:
        return None, True, str(exc)
    if resolved.is_symlink():
        return None, True, f"Skipped symlink: {rel_path}"
    if not resolved.is_file():
        return None, False, f"Missing or non-regular file: {rel_path}"
    try:
        if resolved.stat().st_size > MAX_FILE_BYTES:
            return None, True, f"File exceeds MAX_FILE_BYTES: {rel_path}"
        raw = resolved.read_bytes()
    except OSError as exc:
        return None, False, f"Failed reading {rel_path}: {exc}"
    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return None, True, f"Skipped binary file: {rel_path}"
    return raw.decode("utf-8", errors="replace"), False, None


def scan_added_secrets(pr: PRContext) -> SecretsScanResult:
    """Scan added lines of changed text files for hard-coded secrets and redact values."""
    base_dir = Path(pr.base_dir)
    head_dir = Path(pr.head_dir)
    findings: list[Finding] = []
    files_scanned = 0
    skipped_files = 0
    errors: list[str] = []

    for fd in sorted(pr.file_details, key=lambda item: item.path):
        if fd.status not in ("A", "M", "R"):
            continue
        head_text, head_skipped, head_err = _read_text_allowing_dash_filename(head_dir, fd.path)
        if head_text is None:
            if head_skipped:
                skipped_files += 1
            elif head_err:
                errors.append(head_err)
            continue

        base_lines: list[str] = []
        if fd.status in ("M", "R"):
            base_rel = fd.old_path or fd.path
            base_text, base_skipped, base_err = _read_text_allowing_dash_filename(base_dir, base_rel)
            if base_text is not None:
                base_lines = base_text.splitlines()
            elif base_skipped:
                skipped_files += 1
            elif base_err:
                errors.append(base_err)

        files_scanned += 1
        base_secret_ids = {
            hit.identity
            for idx, line in enumerate(base_lines, start=1)
            for hit in _scan_line_for_secrets(idx, line)
        }

        head_lines = head_text.splitlines()
        added_lines = _extract_added_lines(base_lines, head_lines)
        for line_no, line_text in added_lines:
            for hit in _scan_line_for_secrets(line_no, line_text):
                if hit.identity in base_secret_ids:
                    continue
                sha_prefix = hit.value_sha256[:SHA256_PREFIX_LEN]
                location = Location(path=fd.path, start_line=hit.line_no, end_line=hit.line_no)
                ev_data = {
                    "pattern": hit.pattern,
                    "redacted": hit.redacted,
                    "length": hit.length,
                    "sha256_prefix": sha_prefix,
                }
                evidence = Evidence(tool="secrets", kind="secret_match", data=ev_data)
                key_ev = {"pattern": hit.pattern, "sha256_prefix": sha_prefix, "line": hit.line_no}
                findings.append(
                    Finding(
                        id=make_finding_id("SEC_secret", location, key_ev),
                        agent="security",
                        category="SEC_secret",
                        title=f"Hard-coded secret detected ({hit.pattern})",
                        severity="high",
                        confidence=SECRET_CONFIDENCE,
                        location=location,
                        evidence=[evidence],
                        explanation=(
                            f"Potential hard-coded secret matching pattern '{hit.pattern}' "
                            f"detected at line {hit.line_no} (redacted={hit.redacted})."
                        ),
                        suggestion="Move credentials to environment variables or a secret manager.",
                        introduced_by_pr=True,
                    )
                )

    findings.sort(key=lambda f: (f.location.path, f.location.start_line or 0, f.id))
    return SecretsScanResult(
        findings=tuple(findings),
        files_scanned=files_scanned,
        skipped_files=skipped_files,
        errors=tuple(sorted(set(errors))),
    )

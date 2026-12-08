"""Function-level complexity extraction, base percentile baseline, and debt detection."""

from __future__ import annotations

import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import lizard
import tree_sitter_python as tspython
from tree_sitter import Language, Node, Parser

from prreview.agents.dependency.resolve import EXCLUDED_DIR_PARTS, TEST_DIR_PARTS, is_test_path
from prreview.nodes.ingest import BINARY_SNIFF_BYTES, MAX_FILE_BYTES, IngestError, safe_resolve_in_worktree
from prreview.schemas import ChangedFile, Evidence, Finding, Location, PRContext, Severity, make_finding_id

# Calibrated thresholds (named constants; to be calibrated on DEV split only in Phase 5).
ABS_FLOOR = 10
ABS_P95_FALLBACK = 15
MIN_DELTA = 5
HIGH_DELTA = 8
MIN_DISTRIBUTION_FUNCTIONS = 20
MAX_DISTRIBUTION_FILES = 300
MAX_DEBT_FINDINGS = 10

COMPLEXITY_CONFIDENCE_EXISTING = 0.85
COMPLEXITY_CONFIDENCE_NEW = 0.8
UNTESTED_CONFIDENCE = 0.75

_PY_LANGUAGE = Language(tspython.language())
_PARSER = Parser(_PY_LANGUAGE)


@dataclass(frozen=True)
class ClassSpan:
    """1-indexed line span of a Python `class_definition`."""

    name: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class FunctionMetrics:
    """Complexity metrics for a single qualified function extracted via lizard."""

    qualified_name: str
    start_line: int
    end_line: int
    ccn: int
    nloc: int
    params: int


@dataclass(frozen=True)
class FileComplexityResult:
    """Extracted functions plus parse/skip status for one Python source file."""

    functions: tuple[FunctionMetrics, ...]
    has_syntax_error: bool
    skipped: bool = False
    error: str | None = None


@dataclass(frozen=True)
class DistributionBaseline:
    """Repository-relative CCN baseline computed from non-test base source files."""

    p90: float
    p95: float
    p90_threshold: float
    p95_threshold: float
    distribution_functions: int
    distribution_truncated: bool
    parse_errors: int
    files_skipped: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class ComplexityAnalysis:
    """Outputs of deterministic complexity-delta analysis across changed source files."""

    findings: tuple[Finding, ...]
    baseline: DistributionBaseline
    functions_analyzed: int
    functions_flagged: int
    max_ccn_after: int
    max_delta_ccn: int
    parse_errors: int
    files_skipped: int
    truncated: bool
    errors: tuple[str, ...]


def _is_excluded_source_dir(dir_name: str) -> bool:
    return (
        dir_name in EXCLUDED_DIR_PARTS
        or dir_name in TEST_DIR_PARTS
        or dir_name == "__pycache__"
        or dir_name.startswith(".")
    )


def read_worktree_text_safely(worktree_root: Path, rel_path: str) -> tuple[str | None, bool, str | None]:
    """Read UTF-8 text from `rel_path` inside `worktree_root`, enforcing sandbox rules.

    Returns ``(text, was_skipped, error_message)``. Symlinks, escapes, binaries, and
    files larger than ``MAX_FILE_BYTES`` are marked ``was_skipped=True``.
    """
    try:
        resolved = safe_resolve_in_worktree(worktree_root, rel_path)
    except IngestError as exc:
        return None, True, str(exc)

    if resolved.is_symlink():
        return None, True, f"Skipped symlink: {rel_path}"
    if not resolved.is_file():
        return None, False, f"Missing or non-regular file: {rel_path}"

    try:
        size = resolved.stat().st_size
        if size > MAX_FILE_BYTES:
            return None, True, f"File exceeds MAX_FILE_BYTES ({size} > {MAX_FILE_BYTES}): {rel_path}"
        raw = resolved.read_bytes()
    except OSError as exc:
        return None, False, f"Failed reading {rel_path}: {exc}"

    if b"\x00" in raw[:BINARY_SNIFF_BYTES]:
        return None, True, f"Skipped binary file: {rel_path}"
    return raw.decode("utf-8", errors="replace"), False, None


def _collect_class_spans(node: Node, source: bytes, out: list[ClassSpan]) -> None:
    if node.type == "class_definition":
        name_node = node.child_by_field_name("name")
        if name_node is not None:
            cls_name = source[name_node.start_byte : name_node.end_byte].decode("utf-8", errors="replace")
            if cls_name:
                out.append(
                    ClassSpan(
                        name=cls_name,
                        start_line=node.start_point[0] + 1,
                        end_line=node.end_point[0] + 1,
                    )
                )
    for child in node.children:
        _collect_class_spans(child, source, out)


def extract_class_spans(source_text: str) -> tuple[list[ClassSpan], bool]:
    """Return all `class_definition` line spans and whether tree-sitter saw syntax errors."""
    raw = source_text.encode("utf-8", errors="replace")
    tree = _PARSER.parse(raw)
    spans: list[ClassSpan] = []
    _collect_class_spans(tree.root_node, raw, spans)
    spans.sort(key=lambda s: (s.start_line, -s.end_line, s.name))
    return spans, bool(tree.root_node.has_error)


def _qualify_name(raw_name: str, start_line: int, class_spans: Sequence[ClassSpan]) -> str:
    # Design note: lizard omits enclosing class names in Python, whereas decorators shift
    # function start lines. Checking which class_definition spans enclose lizard's start_line
    # cleanly produces `Outer::Inner::method` and keeps lizard's `outer.inner` for nested defs.
    enclosing = [s for s in class_spans if s.start_line <= start_line <= s.end_line]
    enclosing.sort(key=lambda s: (s.start_line, -s.end_line, s.name))
    if not enclosing:
        return raw_name
    prefix = "::".join(s.name for s in enclosing)
    return f"{prefix}::{raw_name}"


def analyze_source_functions(rel_path: str, source_text: str) -> FileComplexityResult:
    """Analyze Python source text in memory with lizard and qualify function names."""
    class_spans, has_syntax_error = extract_class_spans(source_text)
    analysis = lizard.analyze_file.analyze_source_code(rel_path, source_text)
    ordered = sorted(
        analysis.function_list, key=lambda fn: (int(fn.start_line), int(fn.end_line), str(fn.name))
    )

    seen_counts: Counter[str] = Counter()
    results: list[FunctionMetrics] = []
    for fn in ordered:
        base_qname = _qualify_name(str(fn.name), int(fn.start_line), class_spans)
        seen_counts[base_qname] += 1
        occ = seen_counts[base_qname]
        qname = base_qname if occ == 1 else f"{base_qname}#{occ}"
        results.append(
            FunctionMetrics(
                qualified_name=qname,
                start_line=int(fn.start_line),
                end_line=int(fn.end_line),
                ccn=int(fn.cyclomatic_complexity),
                nloc=int(fn.nloc),
                params=int(fn.parameter_count),
            )
        )

    return FileComplexityResult(functions=tuple(results), has_syntax_error=has_syntax_error)


def _read_and_analyze_file(worktree_root: Path, rel_path: str) -> FileComplexityResult:
    text, skipped, err = read_worktree_text_safely(worktree_root, rel_path)
    if text is None:
        return FileComplexityResult(
            functions=(), has_syntax_error=not skipped and err is not None, skipped=skipped, error=err
        )
    res = analyze_source_functions(rel_path, text)
    if res.has_syntax_error:
        return FileComplexityResult(
            functions=res.functions,
            has_syntax_error=True,
            error=f"Syntax error while parsing {rel_path}",
        )
    return res


def _linear_percentile(sorted_values: Sequence[int | float], q: float) -> float:
    """Compute a deterministic linear-interpolated quantile in `[0.0, 1.0]`."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = q * (len(sorted_values) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = pos - lo
    return float(sorted_values[lo]) * (1.0 - frac) + float(sorted_values[hi]) * frac


def _list_base_source_files(base_dir: Path) -> tuple[list[str], int]:
    """Walk `base_dir` for candidate non-test `.py` files in deterministic sorted order."""
    base_resolved = base_dir.resolve()
    rel_paths: list[str] = []
    skipped = 0

    for cur_dir, dirnames, filenames in os.walk(base_resolved, followlinks=False):
        cur_path = Path(cur_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            child = cur_path / dname
            if child.is_symlink() or _is_excluded_source_dir(dname):
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            fpath = cur_path / fname
            if fpath.is_symlink():
                skipped += 1
                continue
            resolved = fpath.resolve()
            if not resolved.is_relative_to(base_resolved):
                skipped += 1
                continue
            rel = resolved.relative_to(base_resolved).as_posix()
            if is_test_path(rel):
                continue
            rel_paths.append(rel)

    rel_paths.sort()
    return rel_paths, skipped


def compute_base_distribution(base_dir: Path) -> DistributionBaseline:
    """Compute base p90/p95 CCN thresholds across non-test source files."""
    all_files, files_skipped = _list_base_source_files(base_dir)
    truncated = len(all_files) > MAX_DISTRIBUTION_FILES
    selected = all_files[:MAX_DISTRIBUTION_FILES]

    ccns: list[int] = []
    parse_errors = 0
    errors: list[str] = []

    for rel in selected:
        res = _read_and_analyze_file(base_dir, rel)
        if res.skipped:
            files_skipped += 1
            if res.error:
                errors.append(res.error)
            continue
        if res.has_syntax_error:
            parse_errors += 1
            if res.error:
                errors.append(res.error)
        ccns.extend(fn.ccn for fn in res.functions)

    if len(ccns) < MIN_DISTRIBUTION_FUNCTIONS:
        return DistributionBaseline(
            p90=float(ABS_FLOOR),
            p95=float(ABS_P95_FALLBACK),
            p90_threshold=float(ABS_FLOOR),
            p95_threshold=float(ABS_P95_FALLBACK),
            distribution_functions=len(ccns),
            distribution_truncated=truncated,
            parse_errors=parse_errors,
            files_skipped=files_skipped,
            errors=tuple(sorted(set(errors))),
        )

    ordered = sorted(ccns)
    p90 = round(_linear_percentile(ordered, 0.90), 4)
    p95 = round(_linear_percentile(ordered, 0.95), 4)
    return DistributionBaseline(
        p90=p90,
        p95=p95,
        p90_threshold=max(p90, float(ABS_FLOOR)),
        p95_threshold=max(p95, float(ABS_FLOOR)),
        distribution_functions=len(ccns),
        distribution_truncated=truncated,
        parse_errors=parse_errors,
        files_skipped=files_skipped,
        errors=tuple(sorted(set(errors))),
    )


def ranges_intersect(start_line: int, end_line: int, changed_ranges: Sequence[tuple[int, int]]) -> bool:
    """Return True if inclusive `[start_line, end_line]` overlaps any changed range."""
    for r_start, r_end in changed_ranges:
        if max(start_line, r_start) <= min(end_line, r_end):
            return True
    return False


def _evaluate_function_candidate(
    *,
    rel_path: str,
    head_fn: FunctionMetrics,
    base_fn: FunctionMetrics | None,
    baseline: DistributionBaseline,
) -> tuple[tuple[int, int, str, int, str], Finding] | None:
    is_new = base_fn is None
    ccn_before = None if base_fn is None else base_fn.ccn
    delta_ccn = head_fn.ccn if base_fn is None else head_fn.ccn - base_fn.ccn

    if head_fn.ccn < baseline.p90_threshold:
        return None
    if not is_new and delta_ccn < MIN_DELTA:
        return None

    severity: Severity = (
        "medium" if head_fn.ccn >= baseline.p95_threshold and delta_ccn >= HIGH_DELTA else "low"
    )
    confidence = COMPLEXITY_CONFIDENCE_NEW if is_new else COMPLEXITY_CONFIDENCE_EXISTING
    location = Location(path=rel_path, start_line=head_fn.start_line, end_line=head_fn.end_line)

    ev_data: dict[str, Any] = {
        "function": head_fn.qualified_name,
        "is_new": is_new,
        "ccn_before": ccn_before,
        "ccn_after": head_fn.ccn,
        "delta_ccn": delta_ccn,
        "nloc_before": None if base_fn is None else base_fn.nloc,
        "nloc_after": head_fn.nloc,
        "params_before": None if base_fn is None else base_fn.params,
        "params_after": head_fn.params,
        "p90": baseline.p90,
        "p95": baseline.p95,
    }
    evidence = Evidence(tool="lizard", kind="metric_delta", data=ev_data)
    finding_id = make_finding_id("DEBT_complexity", location, [evidence])

    if is_new:
        title = f"New high-complexity function {head_fn.qualified_name} (CCN={head_fn.ccn})"
        explanation = (
            f"Function {head_fn.qualified_name} was introduced with cyclomatic complexity {head_fn.ccn} "
            f"(NLOC={head_fn.nloc}, params={head_fn.params}), "
            f"exceeding the threshold {baseline.p90_threshold:.1f}."
        )
    else:
        title = (
            f"Complexity increased in {head_fn.qualified_name} ({ccn_before} -> {head_fn.ccn}, +{delta_ccn})"
        )
        explanation = (
            f"Cyclomatic complexity of {head_fn.qualified_name} increased by {delta_ccn} "
            f"(from {ccn_before} to {head_fn.ccn}), exceeding threshold {baseline.p90_threshold:.1f}."
        )

    finding = Finding(
        id=finding_id,
        agent="debt",
        category="DEBT_complexity",
        title=title,
        severity=severity,
        confidence=confidence,
        location=location,
        evidence=[evidence],
        explanation=explanation,
        suggestion="Split complex branches into smaller single-purpose helpers.",
        introduced_by_pr=True,
    )
    sort_key = (-delta_ccn, -head_fn.ccn, rel_path, head_fn.start_line, head_fn.qualified_name)
    return sort_key, finding


def _changed_source_python_files(file_details: Sequence[ChangedFile]) -> list[ChangedFile]:
    return sorted(
        (
            fd
            for fd in file_details
            if fd.category == "source" and fd.path.endswith(".py") and fd.status != "D"
        ),
        key=lambda fd: fd.path,
    )


def analyze_complexity_deltas(pr: PRContext, *, max_findings: int = MAX_DEBT_FINDINGS) -> ComplexityAnalysis:
    """Compare changed source functions in `pr` against base complexity and repository percentiles."""
    base_dir = Path(pr.base_dir)
    head_dir = Path(pr.head_dir)
    baseline = compute_base_distribution(base_dir)

    candidates: list[tuple[tuple[int, int, str, int, str], Finding]] = []
    parse_errors = baseline.parse_errors
    files_skipped = baseline.files_skipped
    errors = list(baseline.errors)
    functions_analyzed = 0
    max_ccn_after = 0
    max_delta_ccn = 0

    for fd in _changed_source_python_files(pr.file_details):
        if not fd.changed_ranges:
            continue
        head_res = _read_and_analyze_file(head_dir, fd.path)
        if head_res.skipped:
            files_skipped += 1
            if head_res.error:
                errors.append(head_res.error)
            continue
        if head_res.has_syntax_error:
            parse_errors += 1
            if head_res.error:
                errors.append(head_res.error)

        base_map: dict[str, FunctionMetrics] = {}
        if fd.status in ("M", "R"):
            base_rel = fd.old_path or fd.path
            base_res = _read_and_analyze_file(base_dir, base_rel)
            if base_res.skipped:
                files_skipped += 1
                if base_res.error:
                    errors.append(base_res.error)
            elif base_res.has_syntax_error:
                parse_errors += 1
                if base_res.error:
                    errors.append(base_res.error)
            base_map = {fn.qualified_name: fn for fn in base_res.functions}

        for head_fn in head_res.functions:
            if not ranges_intersect(head_fn.start_line, head_fn.end_line, fd.changed_ranges):
                continue
            functions_analyzed += 1
            base_fn = base_map.get(head_fn.qualified_name)
            delta_ccn = head_fn.ccn if base_fn is None else head_fn.ccn - base_fn.ccn
            max_ccn_after = max(max_ccn_after, head_fn.ccn)
            max_delta_ccn = max(max_delta_ccn, delta_ccn)

            evaluated = _evaluate_function_candidate(
                rel_path=fd.path,
                head_fn=head_fn,
                base_fn=base_fn,
                baseline=baseline,
            )
            if evaluated is not None:
                candidates.append(evaluated)

    candidates.sort(key=lambda item: item[0])
    total_flagged = len(candidates)
    cap = max(0, max_findings)
    truncated = total_flagged > cap
    kept_findings = tuple(item[1] for item in candidates[:cap])

    return ComplexityAnalysis(
        findings=kept_findings,
        baseline=baseline,
        functions_analyzed=functions_analyzed,
        functions_flagged=total_flagged,
        max_ccn_after=max_ccn_after,
        max_delta_ccn=max_delta_ccn,
        parse_errors=parse_errors,
        files_skipped=files_skipped,
        truncated=truncated,
        errors=tuple(sorted(set(errors))),
    )

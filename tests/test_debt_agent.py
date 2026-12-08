"""Unit tests for the deterministic Technical-Debt Detector (Phase 3a-1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from prreview.agents.debt import complexity as complexity_mod
from prreview.agents.debt.agent import analyze_debt
from prreview.agents.debt.complexity import analyze_source_functions
from prreview.schemas import ChangedFile, PRContext


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _complex_body(branches: int, *, body_indent: str = "    ") -> str:
    lines = [f"{body_indent}total = 0"]
    for idx in range(branches):
        lines.append(f"{body_indent}if x > {idx}:")
        lines.append(f"{body_indent}    total += {idx + 1}")
    lines.append(f"{body_indent}return total")
    return "\n".join(lines)


def _make_pr(
    base_dir: Path,
    head_dir: Path,
    file_details: list[ChangedFile],
) -> PRContext:
    return PRContext(
        repo="local/test",
        base_sha="0" * 40,
        head_sha="1" * 40,
        base_dir=str(base_dir),
        head_dir=str(head_dir),
        changed_files=[fd.path for fd in file_details],
        languages={"python": len(file_details)},
        file_details=file_details,
    )


def test_qualified_names_decorated_property_nested_async_and_conditional() -> None:
    src = """\
class Outer:
    class Inner:
        @staticmethod
        @property_like
        def deep(a, b):
            if a and b:
                return 1
            return 0

    @property
    def value(self):
        return 1

    @value.setter
    def value(self, v):
        self._v = v

async def fetch(x):
    def inner(y):
        if y:
            return y + 1
        return 0
    return inner(x)

if True:
    def cond():
        return 1
else:
    def cond():
        return 2
"""
    res = analyze_source_functions("pkg/mod.py", src)
    qnames = [fn.qualified_name for fn in res.functions]
    assert qnames == [
        "Outer::Inner::deep",
        "Outer::value",
        "Outer::value#2",
        "fetch",
        "fetch.inner",
        "cond",
        "cond#2",
    ]
    assert not res.has_syntax_error


def test_changed_range_intersection_and_untouched_complex_ignored(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    source = (
        "def untouched_huge(x):\n"
        + _complex_body(14)
        + "\n\n"
        + "def small_helper(x):\n"
        + "    return x + 1\n"
    )
    new_source = (
        "def untouched_huge(x):\n"
        + _complex_body(14)
        + "\n\n"
        + "def small_helper(x):\n"
        + _complex_body(12)
        + "\n"
    )
    _write(base / "src/app/mod.py", source)
    _write(head / "src/app/mod.py", new_source)
    _write(head / "tests/test_app.py", "def test_ok():\n    assert True\n")

    head_lines = new_source.splitlines()
    small_start = head_lines.index("def small_helper(x):") + 1
    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/app/mod.py",
                status="M",
                category="source",
                changed_ranges=[(small_start, len(head_lines))],
            ),
            ChangedFile(path="tests/test_app.py", status="A", category="test", changed_ranges=[(1, 2)]),
        ],
    )
    report = analyze_debt(pr)
    assert report.status == "ok"
    assert report.metrics["functions_analyzed"] == 1.0
    assert len(report.findings) == 1
    finding = report.findings[0]
    assert finding.category == "DEBT_complexity"
    assert finding.evidence[0].data["function"] == "small_helper"
    assert finding.evidence[0].data["ccn_before"] == 1
    assert finding.evidence[0].data["ccn_after"] == 13
    assert finding.evidence[0].data["delta_ccn"] == 12


def test_new_deleted_renamed_same_file_and_cross_file_rename(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _write(
        base / "src/app/old_mod.py",
        "class Worker:\n    def old_name(self, x):\n"
        + _complex_body(11, body_indent="        ")
        + "\n\n    def removed_fn(self):\n        return 1\n",
    )
    _write(
        head / "src/app/new_mod.py",
        "class Worker:\n    def renamed_method(self, x):\n"
        + _complex_body(11, body_indent="        ")
        + "\n",
    )
    _write(head / "tests/test_worker.py", "def test_w():\n    pass\n")

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/app/new_mod.py",
                old_path="src/app/old_mod.py",
                status="R",
                category="source",
                changed_ranges=[(2, 30)],
            ),
            ChangedFile(path="src/app/deleted.py", status="D", category="source", changed_ranges=[]),
            ChangedFile(path="tests/test_worker.py", status="M", category="test", changed_ranges=[(1, 2)]),
        ],
    )
    report = analyze_debt(pr)
    assert report.status == "ok"
    assert len(report.findings) == 1
    ev = report.findings[0].evidence[0].data
    assert ev["function"] == "Worker::renamed_method"
    assert ev["is_new"] is True
    assert ev["ccn_before"] is None
    assert ev["ccn_after"] == 12


def test_cross_file_rename_matches_old_path_base_function(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _write(
        base / "src/app/a.py",
        "class Svc:\n    def run(self, x):\n" + _complex_body(10, body_indent="        ") + "\n",
    )
    _write(
        head / "src/app/b.py",
        "class Svc:\n    def run(self, x):\n" + _complex_body(11, body_indent="        ") + "\n",
    )
    _write(head / "tests/test_b.py", "def test_b():\n    pass\n")

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/app/b.py",
                old_path="src/app/a.py",
                status="R",
                category="source",
                changed_ranges=[(2, 30)],
            ),
            ChangedFile(path="tests/test_b.py", status="A", category="test", changed_ranges=[(1, 2)]),
        ],
    )
    report = analyze_debt(pr)
    # delta_ccn == 1 (< MIN_DELTA=5), so existing renamed method must NOT be flagged.
    assert report.findings == []
    assert report.metrics["functions_analyzed"] == 1.0


def test_percentile_fallback_and_distribution_file_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"

    # Case 1: fewer than 20 functions -> falls back to ABS_FLOOR=10, ABS_P95_FALLBACK=15
    _write(base / "src/m.py", "def a(x):\n    return x\n")
    _write(head / "src/m.py", "def a(x):\n" + _complex_body(10) + "\n")
    _write(head / "tests/test_m.py", "def test_m():\n    pass\n")
    pr_small = _make_pr(
        base,
        head,
        [
            ChangedFile(path="src/m.py", status="M", category="source", changed_ranges=[(1, 30)]),
            ChangedFile(path="tests/test_m.py", status="A", category="test", changed_ranges=[(1, 2)]),
        ],
    )
    rep_small = analyze_debt(pr_small)
    assert rep_small.metrics["distribution_functions"] == 1.0
    assert rep_small.metrics["p90"] == 10.0
    assert rep_small.metrics["p95"] == 15.0
    assert rep_small.findings[0].severity == "low"

    # Case 2: distribution file cap triggers distribution_truncated=1.0
    for idx in range(5):
        _write(base / f"src/f{idx}.py", "\n".join(f"def g{j}():\n    return {j}\n" for j in range(6)))
    monkeypatch.setattr(complexity_mod, "MAX_DISTRIBUTION_FILES", 3)
    rep_capped = analyze_debt(pr_small)
    assert rep_capped.metrics["distribution_truncated"] == 1.0
    assert rep_capped.metrics["distribution_functions"] <= 19.0


def test_thresholds_severity_and_max_findings_cap(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"

    # Seed >= 20 simple base functions so percentile path runs (p90=1, p95=1, floor=10).
    base_funcs = "\n".join(f"def base_{i}(x):\n    return x + {i}\n" for i in range(25))
    _write(base / "src/base_pool.py", base_funcs)
    _write(head / "src/base_pool.py", base_funcs)

    head_funcs: list[str] = []
    for idx in range(12):
        # First 12 functions get CCN = 10..21; delta >= 9 for all when new.
        head_funcs.append(f"def complex_{idx}(x):\n" + _complex_body(10 + idx) + "\n")
    new_text = "\n".join(head_funcs)
    _write(base / "src/big.py", "# empty\n")
    _write(head / "src/big.py", new_text)

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/big.py",
                status="M",
                category="source",
                changed_ranges=[(1, len(new_text.splitlines()))],
            )
        ],
    )
    report = analyze_debt(pr)
    assert len(report.findings) == complexity_mod.MAX_DEBT_FINDINGS
    assert report.metrics["truncated"] == 1.0
    assert report.metrics["functions_flagged"] == 12.0
    # 9 highest-delta DEBT_complexity + 1 DEBT_untested == 10 total.
    comp_findings = [f for f in report.findings if f.category == "DEBT_complexity"]
    untested_findings = [f for f in report.findings if f.category == "DEBT_untested"]
    assert len(comp_findings) == 9
    assert len(untested_findings) == 1
    deltas = [f.evidence[0].data["delta_ccn"] for f in comp_findings]
    assert deltas == sorted(deltas, reverse=True)
    assert comp_findings[0].severity == "medium"


def test_tests_touched_variants(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _write(base / "src/a.py", "def f():\n    return 1\n")
    _write(head / "src/a.py", "def f():\n    return 2\n")
    _write(head / "README.md", "# Docs\n")
    _write(head / "tests/test_a.py", "def test_f():\n    assert True\n")

    # Docs only -> no DEBT_untested
    pr_docs = _make_pr(
        base, head, [ChangedFile(path="README.md", status="M", category="docs", changed_ranges=[(1, 1)])]
    )
    assert analyze_debt(pr_docs).findings == []

    # Rename-only -> no DEBT_untested (only A or M triggers)
    pr_ren = _make_pr(
        base,
        head,
        [
            ChangedFile(
                path="src/a.py", old_path="src/old_a.py", status="R", category="source", changed_ranges=[]
            )
        ],
    )
    assert analyze_debt(pr_ren).findings == []

    # Source + test -> no DEBT_untested
    pr_both = _make_pr(
        base,
        head,
        [
            ChangedFile(path="src/a.py", status="M", category="source", changed_ranges=[(1, 2)]),
            ChangedFile(path="tests/test_a.py", status="M", category="test", changed_ranges=[(1, 2)]),
        ],
    )
    assert analyze_debt(pr_both).findings == []

    # Source only -> one low DEBT_untested on first sorted path, never claiming coverage
    pr_src = _make_pr(
        base,
        head,
        [
            ChangedFile(path="src/z.py", status="A", category="source", changed_ranges=[(1, 1)]),
            ChangedFile(path="src/a.py", status="M", category="source", changed_ranges=[(1, 2)]),
        ],
    )
    rep = analyze_debt(pr_src)
    assert len(rep.findings) == 1
    f = rep.findings[0]
    assert f.category == "DEBT_untested"
    assert f.severity == "low"
    assert f.location.path == "src/a.py"
    assert f.evidence[0].tool == "lizard"
    assert f.evidence[0].kind == "tests_touched"
    assert f.evidence[0].data["changed_source_files"] == ["src/a.py", "src/z.py"]
    assert "coverage" not in f.title.lower()


def test_syntax_error_symlink_and_determinism(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    _write(base / "src/a.py", "def f():\n    return 1\n")
    _write(head / "src/a.py", "def f(:\n    return 1\n")
    outside = tmp_path / "outside.py"
    outside.write_text("def x():\n    return 1\n", encoding="utf-8")
    (head / "src/link.py").symlink_to(outside)

    pr = _make_pr(
        base,
        head,
        [
            ChangedFile(path="src/a.py", status="M", category="source", changed_ranges=[(1, 2)]),
            ChangedFile(path="src/link.py", status="A", category="source", changed_ranges=[(1, 2)]),
        ],
    )
    rep1 = analyze_debt(pr)
    rep2 = analyze_debt(pr)
    assert rep1.status == "partial"
    assert rep1.metrics["parse_errors"] >= 1.0
    assert rep1.metrics["files_skipped"] >= 1.0
    assert rep1.model_dump_json() == rep2.model_dump_json()

"""Unit tests for layer rules, config validation, AR1-AR6 detections, and `analyze_dependencies` (2c)."""

from __future__ import annotations

from pathlib import Path

import pytest

from prreview.agents.dependency.agent import analyze_dependencies
from prreview.agents.dependency.layers import (
    CONFIDENCE_LAZY,
    CONFIDENCE_PKG_INIT_CYCLE,
    LayerSpec,
    layer_index,
    load_architecture_config,
)
from prreview.schemas import ChangedFile, PRContext

_ARCH_YAML = """\
source_roots: ["src"]
layers:
  - {name: interface,      modules: ["myapp.api", "myapp.cli"]}
  - {name: application,    modules: ["myapp.services"]}
  - {name: domain,         modules: ["myapp.domain"]}
  - {name: infrastructure, modules: ["myapp.db", "myapp.clients"]}
forbidden:
  - {from: "*", to: ["myapp.legacy"], reason: "no new legacy imports"}
  - {from: "myapp.api", to: "myapp.experimental", reason: "no experimental from api"}
thresholds:
  max_new_fanout: 2
  max_new_fanin: 2
  max_blast_radius_ratio: 0.30
  instability_shift: 0.25
"""


def _write_tree(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def test_config_validation_rejects_typos_and_non_positive_thresholds(tmp_path: Path) -> None:
    valid_path = tmp_path / "architecture.yaml"
    valid_path.write_text(_ARCH_YAML, encoding="utf-8")
    cfg = load_architecture_config(valid_path)
    assert cfg.thresholds.max_new_fanout == 2

    typo_path = tmp_path / "typo.yaml"
    typo_path.write_text("source_roots: ['src']\nthreshlds:\n  max_new_fanout: 5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid architecture config"):
        load_architecture_config(typo_path)

    bad_thresh = tmp_path / "zero.yaml"
    bad_thresh.write_text("thresholds:\n  max_new_fanout: 0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid architecture config"):
        load_architecture_config(bad_thresh)


def test_layer_index_uses_longest_matching_prefix() -> None:
    layers = [
        LayerSpec(name="application", modules=["myapp.services"]),
        LayerSpec(name="special_infra", modules=["myapp.services.db"]),
    ]
    assert layer_index("myapp.services.orders", layers) == (0, "application")
    assert layer_index("myapp.services.db.pool", layers) == (1, "special_infra")
    assert layer_index("myapp.other", layers) is None


def test_config_comes_from_base_not_head_and_new_in_head_only(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "architecture.yaml": _ARCH_YAML,
        "src/myapp/__init__.py": "",
        "src/myapp/api/__init__.py": "",
        "src/myapp/api/routes.py": "from myapp.db import repo\n",  # pre-existing bypass in base
        "src/myapp/services/__init__.py": "",
        "src/myapp/services/svc.py": "",
        "src/myapp/domain/__init__.py": "",
        "src/myapp/domain/models.py": "",
        "src/myapp/db/__init__.py": "",
        "src/myapp/db/repo.py": "",
    }
    head_files = dict(base_files)
    # Head weakens architecture.yaml AND adds an upward violation in domain -> services.
    head_files["architecture.yaml"] = "source_roots: ['src']\nlayers: []\n"
    head_files["src/myapp/domain/models.py"] = "from myapp.services import svc\n"

    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["architecture.yaml", "src/myapp/domain/models.py"],
        languages={".py": 1, ".yaml": 1},
    )
    report = analyze_dependencies(pr)
    assert report.metrics["degraded_mode"] == 0.0
    # Pre-existing bypass in api/routes.py is NOT reported; head's upward edge IS reported using base config.
    assert [(f.category, f.location.path) for f in report.findings] == [
        ("AR2_layer_violation", "src/myapp/domain/models.py")
    ]


def test_forbidden_legacy_to_legacy_allowed_and_unlayered_no_ar2_ar6(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "architecture.yaml": _ARCH_YAML,
        "src/myapp/__init__.py": "",
        "src/myapp/api/__init__.py": "",
        "src/myapp/api/routes.py": "",
        "src/myapp/legacy/__init__.py": "",
        "src/myapp/legacy/a.py": "",
        "src/myapp/legacy/b.py": "",
        "src/myapp/experimental/__init__.py": "",
        "src/myapp/experimental/x.py": "",
    }
    head_files = dict(base_files)
    head_files["src/myapp/legacy/a.py"] = "from myapp.legacy import b\n"
    head_files["src/myapp/api/routes.py"] = "from myapp.experimental import x\n"

    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["src/myapp/legacy/a.py", "src/myapp/api/routes.py"],
        languages={".py": 2},
    )
    report = analyze_dependencies(pr)
    # legacy->legacy is allowed; api->experimental triggers forbidden AR2 (not upward/bypass).
    assert len(report.findings) == 1
    assert report.findings[0].category == "AR2_layer_violation"
    assert report.findings[0].location.path == "src/myapp/api/routes.py"


def test_package_init_and_lazy_cycle_dedup_and_confidence(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "architecture.yaml": _ARCH_YAML,
        "src/myapp/__init__.py": "",
        "src/myapp/services/__init__.py": "",
        "src/myapp/services/orders.py": "",
    }
    head_files = dict(base_files)
    # Mutual cycle inside one package subtree with a lazy edge.
    head_files["src/myapp/services/__init__.py"] = "from myapp.services import orders\n"
    head_files["src/myapp/services/orders.py"] = "def f():\n    import myapp.services\n"

    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["src/myapp/services/__init__.py", "src/myapp/services/orders.py"],
        languages={".py": 2},
    )
    report = analyze_dependencies(pr)
    cycles = [f for f in report.findings if f.category == "AR1_cycle"]
    assert len(cycles) == 1
    ev_data = cycles[0].evidence[0].data
    assert ev_data["package_init_cycle"] is True
    assert ev_data["has_lazy_edge"] is True
    assert len(ev_data["added_edges"]) == 2
    assert cycles[0].severity == "medium"
    assert cycles[0].confidence == min(CONFIDENCE_PKG_INIT_CYCLE, CONFIDENCE_LAZY)


def test_instability_shift_skips_new_modules_and_blast_radius_empty_changed(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "src/pkg/__init__.py": "",
        "src/pkg/a.py": "",
        "src/pkg/b.py": "",
        "src/pkg/c.py": "",
        "src/pkg/d.py": "",
    }
    head_files = dict(base_files)
    # New module in head with 3 outgoing edges (not in base -> instability_shift skipped; fanout=3 <= 8).
    head_files["src/pkg/brand_new.py"] = "from pkg import a, b, c\n"
    _write_tree(base, base_files)
    _write_tree(head, head_files)

    # Deleted file or test-only file in changed_files -> changed_modules empty -> no AR4.
    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["tests/test_something.py", "src/pkg/brand_new.py"],
        languages={".py": 2},
        file_details=[ChangedFile(path="src/pkg/deleted.py", status="D")],
    )
    report = analyze_dependencies(pr)
    assert report.metrics["degraded_mode"] == 1.0
    assert [f for f in report.findings if f.category == "AR3_coupling"] == []

    # Now changed_files has only tests/ -> changed_modules empty -> max_blast_ratio == 0.0.
    pr_tests_only = pr.model_copy(update={"changed_files": ["tests/test_something.py"]})
    report2 = analyze_dependencies(pr_tests_only)
    assert report2.metrics["max_blast_ratio"] == 0.0
    assert report2.findings == []


def test_partial_status_on_syntax_error_and_deterministic_json(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {"src/pkg/__init__.py": "", "src/pkg/a.py": "x = 1\n"}
    head_files = {"src/pkg/__init__.py": "", "src/pkg/a.py": "def broken(:\n    pass\n"}
    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["src/pkg/a.py"],
        languages={".py": 1},
    )
    r1 = analyze_dependencies(pr)
    r2 = analyze_dependencies(pr)
    assert r1.status == "partial"
    assert r1.metrics["parse_errors"] == 1.0
    assert r1.errors
    assert r1.model_dump_json() == r2.model_dump_json()


def test_ar3_fanin_fanout_instability_shift_and_ar4_high_vs_medium(tmp_path: Path) -> None:
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "architecture.yaml": _ARCH_YAML,
        "src/myapp/__init__.py": "",
        "src/myapp/api/__init__.py": "",
        "src/myapp/api/a.py": "",
        "src/myapp/api/b.py": "",
        "src/myapp/api/c.py": "",
        "src/myapp/services/__init__.py": "",
        "src/myapp/services/hub.py": "from myapp.domain import core\n",
        "src/myapp/domain/__init__.py": "",
        "src/myapp/domain/core.py": "",
    }
    head_files = dict(base_files)
    # 3 importers added -> hub gains fan_in=3 (> max_new_fanin=2) and instability_shift > 0.25 with 3 edges.
    head_files["src/myapp/api/a.py"] = "from myapp.services import hub\n"
    head_files["src/myapp/api/b.py"] = "from myapp.services import hub\n"
    head_files["src/myapp/api/c.py"] = "from myapp.services import hub\n"
    # api/a -> domain/core skips services (AR6 bypass).
    head_files["src/myapp/api/a.py"] += "from myapp.domain import core\n"

    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=[
            "src/myapp/api/a.py",
            "src/myapp/api/b.py",
            "src/myapp/api/c.py",
            "src/myapp/domain/core.py",
        ],
        languages={".py": 4},
    )
    report = analyze_dependencies(pr)
    by_cat = {f.category: f for f in report.findings}
    assert "AR3_coupling" in by_cat
    assert "AR6_bypass" in by_cat
    assert "AR4_blast_radius" in by_cat
    assert by_cat["AR4_blast_radius"].severity == "medium"
    assert not str(by_cat["AR3_coupling"].location.path).startswith("/")


def test_ar4_repo_relative_p90_suppresses_average_hub_modules(tmp_path: Path) -> None:
    """In a coupled package where top modules reach >0.60, editing a 0.40 (<p90) module does not fire AR4."""
    base = tmp_path / "base"
    head = tmp_path / "head"
    base_files = {
        "architecture.yaml": _ARCH_YAML,
        "src/myapp/__init__.py": "",
        "src/myapp/a.py": "import myapp.mid\nimport myapp.top_hub\n",
        "src/myapp/b.py": "import myapp.mid\nimport myapp.top_hub\n",
        "src/myapp/c.py": "import myapp.top_hub\n",
        "src/myapp/d.py": "import myapp.top_hub\n",
        "src/myapp/mid.py": "import myapp.top_hub\n",
        "src/myapp/top_hub.py": "def top(): return 1\n",
    }
    head_files = dict(base_files)
    head_files["src/myapp/mid.py"] = "import myapp.top_hub\n# harmless body edit\n"

    _write_tree(base, base_files)
    _write_tree(head, head_files)

    pr = PRContext(
        repo=str(tmp_path),
        base_sha="1111111",
        head_sha="2222222",
        base_dir=str(base),
        head_dir=str(head),
        changed_files=["src/myapp/mid.py"],
        languages={".py": 1},
    )
    rep = analyze_dependencies(pr)
    assert not any(f.category == "AR4_blast_radius" for f in rep.findings)

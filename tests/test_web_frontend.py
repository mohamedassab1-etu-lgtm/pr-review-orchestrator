"""Static checks and serving tests for the Phase 7b frontend (`src/prreview/web/static/`).

There is no JavaScript test runner in this project (no Node), so these tests check what Python can
check reliably: the security rules of the frontend (no HTML parsing APIs, no inline code, same-origin
assets), the module import graph, the size budget, and that the server delivers every file with the
CSP and a JavaScript MIME type (module scripts are refused by browsers otherwise).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prreview.config import Settings
from prreview.web.app import STATIC_DIR, create_app
from prreview.web.security import WebSecurityConfig

_TOKEN = "frontend-test-token-0123456789"
_BASE_URL = "http://127.0.0.1:8765"
_MAX_STATIC_BYTES = 250 * 1024

STATIC_FILES = sorted(p for p in STATIC_DIR.rglob("*") if p.is_file())
JS_FILES = [p for p in STATIC_FILES if p.suffix == ".js"]

# Design note: each pattern is an API that turns a string into markup or code. Findings contain
# attacker-controlled text (file names, module names, rule messages), so none of them may appear.
FORBIDDEN_JS = {
    "innerHTML": re.compile(r"\binnerHTML\b"),
    "outerHTML": re.compile(r"\bouterHTML\b"),
    "insertAdjacentHTML": re.compile(r"\binsertAdjacentHTML\b"),
    "document.write": re.compile(r"\bdocument\s*\.\s*write(ln)?\b"),
    "eval": re.compile(r"(?<![\w.])eval\s*\("),
    "new Function": re.compile(r"\bnew\s+Function\s*\("),
    "string timer": re.compile(r"\bset(Timeout|Interval)\s*\(\s*[\"'`]"),
    "createContextualFragment": re.compile(r"\bcreateContextualFragment\b"),
    "DOMParser": re.compile(r"\bDOMParser\b"),
    "setAttribute on*": re.compile(r"setAttribute\(\s*[\"'`]on", re.IGNORECASE),
    "javascript: URL": re.compile(r"javascript:", re.IGNORECASE),
}


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        prreview_workdir=tmp_path / "workdir",
        trace_dir=tmp_path / "traces",
        llm_cache_dir=tmp_path / "llm_cache",
        sandbox_mode="none",
    )


def _client(tmp_path: Path, repo_root: Path | None = None) -> TestClient:
    sec = WebSecurityConfig(
        host="127.0.0.1", port=8765, token=_TOKEN, allowed_roots=((tmp_path / "workdir").resolve(),)
    )
    root = repo_root or Path(__file__).resolve().parents[1]
    app = create_app(_settings(tmp_path), security=sec, repo_root=root, runs_dir=tmp_path / "ui_runs")
    return TestClient(app, base_url=_BASE_URL)


class _AssetCollector(HTMLParser):
    """Collect every URL-bearing attribute plus inline script/style/handler usage."""

    def __init__(self) -> None:
        super().__init__()
        self.urls: list[str] = []
        self.inline_scripts = 0
        self.style_attrs: list[str] = []
        self.handler_attrs: list[str] = []
        self.style_tags = 0
        self._in_script_without_src = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        names = {k.lower(): (v or "") for k, v in attrs}
        for key in ("src", "href", "action", "formaction", "poster"):
            if key in names:
                self.urls.append(names[key])
        if "style" in names:
            self.style_attrs.append(tag)
        self.handler_attrs.extend(k for k in names if k.startswith("on"))
        if tag == "style":
            self.style_tags += 1
        if tag == "script" and "src" not in names:
            self._in_script_without_src = True

    def handle_data(self, data: str) -> None:
        if self._in_script_without_src and data.strip():
            self.inline_scripts += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "script":
            self._in_script_without_src = False


def _strip_js_comments(text: str) -> str:
    """Remove // and /* */ comments so the scan looks at code (a comment may name a forbidden API)."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.DOTALL)
    return re.sub(r"(?m)^\s*//.*$", "", text)


def test_expected_frontend_files_exist() -> None:
    rel = {p.relative_to(STATIC_DIR).as_posix() for p in STATIC_FILES}
    for name in (
        "index.html",
        "styles.css",
        "app.js",
        "api.js",
        "favicon.svg",
        "views/review.js",
        "views/evaluation.js",
        "views/explorer.js",
        "views/about.js",
    ):
        assert name in rel, f"missing static file {name}"
    assert any(r.startswith("components/") for r in rel)


def test_static_size_budget() -> None:
    total = sum(p.stat().st_size for p in STATIC_FILES)
    assert total < _MAX_STATIC_BYTES, f"static/ is {total} bytes, budget is {_MAX_STATIC_BYTES}"


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.relative_to(STATIC_DIR).as_posix())
def test_js_has_no_forbidden_dom_or_code_apis(path: Path) -> None:
    code = _strip_js_comments(path.read_text(encoding="utf-8"))
    hits = [name for name, pattern in FORBIDDEN_JS.items() if pattern.search(code)]
    assert not hits, f"{path.name} uses forbidden API(s): {hits}"


def test_forbidden_scan_catches_known_bad_samples() -> None:
    # The scanner itself must work, otherwise the test above proves nothing.
    samples = [
        "el.innerHTML = name;",
        "x.insertAdjacentHTML('beforeend', s)",
        "document.write(s)",
        "eval(code)",
        "const f = new Function('a', body);",
        "setTimeout('alert(1)', 10)",
        "el.setAttribute('onclick', s)",
    ]
    for sample in samples:
        assert any(p.search(sample) for p in FORBIDDEN_JS.values()), sample
    assert not any(p.search("el.textContent = name; obj.evaluate(x);") for p in FORBIDDEN_JS.values())


def test_index_html_has_no_inline_code_and_only_same_origin_assets() -> None:
    parser = _AssetCollector()
    parser.feed((STATIC_DIR / "index.html").read_text(encoding="utf-8"))
    assert parser.inline_scripts == 0
    assert parser.style_tags == 0
    assert parser.style_attrs == []
    assert parser.handler_attrs == []
    assert parser.urls, "index.html should reference its assets"
    for url in parser.urls:
        assert url.startswith(("/static/", "#")), f"non same-origin or unexpected asset URL: {url}"
        assert "//" not in url and ":" not in url


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.relative_to(STATIC_DIR).as_posix())
def test_js_never_references_an_external_origin(path: Path) -> None:
    code = _strip_js_comments(path.read_text(encoding="utf-8"))
    # The only absolute URLs allowed are the SVG namespace and the example launch URL shown as text.
    allowed = {"http://www.w3.org/2000/svg", "http://127.0.0.1:8765/?token="}
    for url in re.findall(r"https?://[^\s\"'`)]+", code):
        assert any(url.startswith(a) for a in allowed), f"{path.name} references {url}"
    for target in re.findall(r"fetch\(\s*[\"'`]([^\"'`]+)", code):
        assert target.startswith("/api"), f"{path.name} fetches {target}"


_IMPORT_RE = re.compile(r"import\s+(?:\{([^}]*)\}|\*\s+as\s+\w+)\s+from\s+\"([^\"]+)\"")
_EXPORT_RE = re.compile(r"export\s+(?:async\s+)?(?:function\*?|const|let|class)\s+([A-Za-z_$][\w$]*)")


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.relative_to(STATIC_DIR).as_posix())
def test_js_imports_resolve_to_existing_exports(path: Path) -> None:
    # Without Node we cannot run `node --check`; this catches the most common break (a wrong
    # path or a renamed export) that would stop the whole module graph from loading.
    code = path.read_text(encoding="utf-8")
    for names, spec in _IMPORT_RE.findall(code):
        assert spec.startswith("./") or spec.startswith("../"), f"{path.name}: non-relative import {spec}"
        target = (path.parent / spec).resolve()
        assert target.is_file(), f"{path.name}: import target missing {spec}"
        assert STATIC_DIR.resolve() in target.parents
        exported = set(_EXPORT_RE.findall(target.read_text(encoding="utf-8")))
        for raw in names.split(","):
            name = raw.strip().split(" as ")[0].strip()
            if name:
                assert name in exported, f"{path.name}: {name} is not exported by {spec}"


def test_node_syntax_check_when_node_is_available() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; syntax is covered by the import-graph test and the browser check")
    for path in JS_FILES:
        proc = subprocess.run(
            [node, "--check", str(path)], capture_output=True, text=True, timeout=30, check=False
        )
        assert proc.returncode == 0, f"{path.name}: {proc.stderr}"


def test_every_static_file_is_served_with_csp_and_right_type(tmp_path: Path) -> None:
    client = _client(tmp_path)
    with client:
        r = client.get("/")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/html")
        for path in STATIC_FILES:
            rel = path.relative_to(STATIC_DIR).as_posix()
            resp = client.get(f"/static/{rel}")
            assert resp.status_code == 200, rel
            csp = resp.headers.get("Content-Security-Policy", "")
            assert "script-src 'self'" in csp and "style-src 'self'" in csp, rel
            assert resp.headers.get("X-Content-Type-Options") == "nosniff"
            ctype = resp.headers["content-type"]
            if path.suffix == ".js":
                assert "javascript" in ctype, f"{rel} served as {ctype}"
            elif path.suffix == ".css":
                assert ctype.startswith("text/css"), f"{rel} served as {ctype}"
            elif path.suffix == ".svg":
                assert ctype.startswith("image/svg+xml"), f"{rel} served as {ctype}"


def test_static_path_traversal_is_refused(tmp_path: Path) -> None:
    client = _client(tmp_path)
    with client:
        for bad in ("../app.py", "..%2Fapp.py", "views/../../security.py"):
            assert client.get(f"/static/{bad}").status_code in {400, 403, 404}


def test_replay_payload_has_fields_the_player_uses(tmp_path: Path) -> None:
    # The replay player schedules trace lines by `ts` and drives the pipeline by `node`/`status`.
    root = tmp_path / "root"
    rp = root / "demo" / "replays" / "toy_ar1"
    rp.mkdir(parents=True)
    final = {
        "verdict": "comment",
        "impact_score": 27,
        "summary": "s",
        "findings": [],
        "analysts": {},
        "cost": {},
        "notices": [],
    }
    (rp / "final.json").write_text(json.dumps(final), encoding="utf-8")
    (rp / "meta.json").write_text(json.dumps({"title": "New import cycle"}), encoding="utf-8")
    lines = [
        {"ts": "2026-12-11T11:57:59.520+00:00", "node": "ingest", "status": "ok", "seconds": 0.1},
        {"ts": "2026-12-11T11:57:59.521+00:00", "node": "plan", "status": "ok", "seconds": 0.0},
    ]
    (rp / "trace.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    client = _client(tmp_path, repo_root=root)
    with client:
        listing = client.get("/api/replays", headers={"X-Prreview-Token": _TOKEN}).json()
        assert [r["name"] for r in listing["replays"]] == ["toy_ar1"]
        detail = client.get("/api/replays/toy_ar1", headers={"X-Prreview-Token": _TOKEN}).json()
    assert detail["final"]["verdict"] == "comment"
    assert detail["meta"]["title"] == "New import cycle"
    assert [t["node"] for t in detail["trace"]] == ["ingest", "plan"]
    assert all({"ts", "node", "status", "seconds"} <= set(t) for t in detail["trace"])


def test_api_client_keeps_token_out_of_the_address_bar() -> None:
    code = (STATIC_DIR / "api.js").read_text(encoding="utf-8")
    assert "sessionStorage" in code
    assert "history.replaceState" in code
    assert "X-Prreview-Token" in code
    assert "localStorage" not in code, "the token must not outlive the tab"

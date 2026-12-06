# Part 11 — Parsing Python Safely with `tree-sitter` (`parse.py`)

Before we can draw a dependency graph, we must answer one basic question for every `.py` file in `base` and `head`: **what does this file import?** Crucially, we must answer this **without ever running or `import`-ing** the analysed code (Security rule `.agents/rules/02-security-sandbox.md`). That is what `src/prreview/agents/dependency/parse.py` does using **`tree-sitter`**.

---

## 1. Source Code as a Tree (AST) & What `tree-sitter` Can and Cannot Do

### 1. In plain words + analogy
To you, a Python file is flat text. To a parser, source code is a nested **tree** (**AST** = *Abstract Syntax Tree*, or more strictly a syntax tree of nodes like `module` -> `if_statement` -> `import_from_statement` -> `dotted_name`).

Why not just use regex (`grep "import "`)? Because regex gets fooled by `# import fake` in comments, `"from x import y"` inside multiline strings, or imports spread across 5 lines inside parentheses `(...)`.

**`tree-sitter`** is a fast C-backed parser library (`tree-sitter==0.27.0` + `tree-sitter-python==0.25.0`) that turns raw Python **bytes** into a walkable syntax tree:
- **What it CAN do:** parse any Python file safely without executing it, tell us exact byte/line positions, distinguish comments/strings from real imports, and **keep working even if one function has broken syntax** (`has_error`).
- **What it CANNOT do:** execute code, evaluate variables (`mod = "os"; importlib.import_module(mod)`), or know which file on disk `from . import sibling` points to (`resolve.py` handles that in Part 12).

```
Source text:
  if TYPE_CHECKING:
      from myapp.api import routes

Syntax Tree:
  module
   └── if_statement
        ├── condition: identifier ("TYPE_CHECKING")
        └── consequence: block
             └── import_from_statement
                  ├── module_name: dotted_name ("myapp.api")
                  └── name: dotted_name ("routes")
```

**Analogy:** Reading code with `grep`/regex is like searching a messy novel with `Ctrl+F` (you hit words spoken by characters inside quotes). `tree-sitter` is a **grammar diagrammer**: it labels every sentence as *narration*, *comment*, *condition*, or *import*, even if one chapter has a typo.

### 2. Why THIS project needs it
- **Security rule (`02-security-sandbox.md`):** Never `import` or `exec` analysed repo code.
- **Design Invariant 1 & 6:** Deterministic syntax extraction; broken syntax on one line gives `has_syntax_error=True` (`status="partial"`) instead of crashing the whole analyst.
- **Course link:** Ch. 3 (safe static parsing tools instead of executing untrusted input).

### 3. The real code (`src/prreview/agents/dependency/parse.py`, lines 14–40, 48–50)
```python
14: _PY_LANGUAGE = Language(tspython.language())
15: _PARSER = Parser(_PY_LANGUAGE)
...
21: @dataclass(frozen=True)
22: class RawImport:
23:     """Single import statement or entry extracted from Python source via tree-sitter."""
24: 
25:     level: int
26:     module: str
27:     names: tuple[str, ...]
28:     line: int
29:     typing_only: bool
30:     lazy: bool
...
33: @dataclass(frozen=True)
34: class ParsedFile:
35:     """Extracted imports and syntax/dynamic-import counts for one Python file."""
36: 
37:     rel_path: str
38:     imports: tuple[RawImport, ...]
39:     dynamic_imports: int
40:     has_syntax_error: bool
...
48: def _node_text(node: Node, source: bytes) -> str:
49:     return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
```
- **Lines 14–15:** Loads the compiled Python grammar once at module import time (`Parser(_PY_LANGUAGE)`).
- **Lines 21–40:** `RawImport` and `ParsedFile` are frozen dataclasses using `tuple` (immutable and safe to share from the parse cache).
- **Lines 48–49:** Crucial detail—`tree-sitter` indexes offsets in **UTF-8 bytes**, NOT Python `str` character indices! Passing `bytes` and slicing `source[start_byte:end_byte]` before `.decode("utf-8")` prevents off-by-one bugs on files with accents like `é` or emojis.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
python -c '
from prreview.agents.dependency.parse import parse_python_bytes
p = parse_python_bytes(b"# import ignored\nimport os\ndef f():\n    import json\n", "demo.py")
for imp in p.imports: print(imp)
'
```
Expected behavior: prints two `RawImport` items (`os` with `lazy=False`, `json` with `lazy=True`), while `# import ignored` is completely skipped.

### 5. What would break if we removed it
If we used Python's built-in `ast.parse()` alone, any single syntax error (`def broken(:`) raises `SyntaxError` and loses *every* import in that file; with `tree-sitter`, we still recover valid imports elsewhere in the file. And if we used regex, strings and comments would pollute the dependency graph with fake modules.

### 6. Honest weaknesses
- `tree-sitter` sees syntax only: `if False: import foo` is still extracted as a runtime import because static parsing does not evaluate `False`.

### 7. Defense line
*"We use `tree-sitter` on raw bytes instead of `exec`/`import` or regex so untrusted code never runs, comments and string literals are ignored, and syntax errors in one function do not hide valid imports elsewhere in the file."*

---

## 2. Walking the Tree & Handling All Python Import Contexts (`parse.py`, lines 67–215)

### 1. In plain words + analogy
Instead of tree-sitter's query language (whose syntax has shifted across releases), `parse.py` writes a simple recursive function `_walk_ast(...)` (`docs/PROJECT_SPEC.md` line 184). As it steps down the tree, it passes down two boolean flags: `typing_only` and `lazy`.

Here are the 7 tree rules inside `_walk_ast` and its extractors:
1. **Skip `string` and `comment` immediately:** prevents fake imports inside docstrings, strings, or `# comments`.
2. **`import_statement` (`import a, b as c`):** creates one `RawImport` per `dotted_name` or `aliased_import` (reading its `"name"` field so `json as js` records `"json"`, not `"js"`).
3. **`import_from_statement` (`from ..core import helpers`):** checks `"module_name"`. In `tree-sitter-python==0.25.0`, relative dots sit inside a `relative_import` node containing `import_prefix` (`..` -> `level=2`) plus an optional `dotted_name` (`"core"`). Wildcard `*` appears as `wildcard_import`, and imported symbols appear as repeated children with field name `"name"`.
4. **`if TYPE_CHECKING:` (`typing_only`):** if an `if_statement`'s `"condition"` is `TYPE_CHECKING` or `typing.TYPE_CHECKING`, **only its `"consequence"` (`if` body)** gets `typing_only=True`. Its `else` / `elif` branches keep the outer `typing_only` value because at runtime `TYPE_CHECKING` is `False`, so the `else` branch actually executes!
5. **`function_definition` and `lambda` (`lazy`):** sets `lazy=True` only when descending into the `"body"` field. Why does this handle `async def` too? Because in **`tree-sitter-python==0.25.0`**, `async def foo():` is represented as the *same* `function_definition` node type (with an `"async"` token child), NOT a separate `async_function_definition` node!
6. **`try / except` blocks:** `_walk_ast` has no special `if` for `try_statement`—it walks right into both `try` and `except` children, keeping `typing_only=False, lazy=False` because fallback imports (like `try: import ujson except ImportError: import json`) are real runtime dependencies.
7. **Dynamic imports (`call` node):** if a function call's `"function"` text is `__import__` or `importlib.import_module`, it increments `dynamic_imports += 1` without guessing the target module name (`docs/PROJECT_SPEC.md` §15: *"Dynamic imports: flag as unresolved, never claim completeness"*).

**Analogy:** `_walk_ast` is a **building surveyor walking room by room** with two clipboards (`typing_only` and `lazy`). Entering a `TYPE_CHECKING` closet flips the `typing_only` switch *for that closet only* (not the hallway `else` door). Entering a function body flips `lazy=True`. Seeing a locked mystery box (`importlib.import_module`) adds 1 tally mark without trying to pry it open.

### 2. Why THIS project needs it
- **Graph conventions (`.agents/rules/01-design-invariants.md`):** *"Typing-only imports (`if TYPE_CHECKING`) are excluded from runtime edges; lazy imports are tagged `lazy=True`."*
- **Cross-version safety (`03-coding-standards.md`):** Manual AST walking is explicit, beginner-readable, and avoids subtle tree-sitter query-capture API churn.

### 3. The real code (`src/prreview/agents/dependency/parse.py`, lines 101–205)

```python
107:     if mod_node.type == "relative_import":
108:         for child in mod_node.children:
109:             if child.type == "import_prefix":
110:                 level = _node_text(child, source).count(".")
111:             elif child.type == "dotted_name":
112:                 module = _node_text(child, source)
113:     else:
114:         module = _node_text(mod_node, source)
```
- **Lines 107–114:** Handles both `from . import sibling` (`level=1, module=""`) and `from ..core import helpers` (`level=2, module="core"`).
- **Lines 117–124:** Uses `node.field_name_for_child(idx) == "name"` to collect every symbol in `from x import a, b as c` (even across multiline `(...)`), and turns `wildcard_import` into `"*"`.

```python
161:     if ntype == "if_statement":
162:         cond = node.child_by_field_name("condition")
163:         is_tc = _is_type_checking_condition(cond, source)
164:         for idx, child in enumerate(node.children):
165:             field = node.field_name_for_child(idx)
166:             if field == "consequence":
167:                 _walk_ast(child, source, typing_only=typing_only or is_tc, ...)
168:             else:
176:                 # `else_clause` / `elif_clause` are NOT inside TYPE_CHECKING.
177:                 _walk_ast(child, source, typing_only=typing_only, ...)
185:         return
186: 
187:     if ntype in ("function_definition", "lambda"):
188:         for idx, child in enumerate(node.children):
189:             field = node.field_name_for_child(idx)
190:             child_lazy = lazy or (field == "body")
191:             _walk_ast(child, source, typing_only=typing_only, lazy=child_lazy, ...)
199:         return
200: 
201:     if ntype == "call":
202:         fn = node.child_by_field_name("function")
203:         if fn is not None and _node_text(fn, source).strip() in ("__import__", "importlib.import_module"):
204:             dynamic_count[0] += 1
```
- **Lines 166–185:** Notice `typing_only or is_tc`—if we were *already* inside an outer `TYPE_CHECKING` block, nested `if` statements stay `typing_only=True`.
- **Lines 187–199:** `child_lazy = lazy or (field == "body")` ensures imports inside functions (`def` and `async def`) are tagged `lazy=True`, while imports inside class bodies (which execute at import time!) stay `lazy=False`.

### Table: Python Import Statement -> `RawImport`

| Python Statement (at top level unless noted) | `level` | `module` | `names` | `typing_only` | `lazy` |
|---|---|---|---|---|---|
| `import os, json as js` | `0`, `0` | `"os"`, `"json"` | `()`, `()` | `False` | `False` |
| `from myapp.services import orders, billing as bill` | `0` | `"myapp.services"` | `("orders", "billing")` | `False` | `False` |
| `from . import sibling` | `1` | `""` | `("sibling",)` | `False` | `False` |
| `from ..core import helpers` | `2` | `"core"` | `("helpers",)` | `False` | `False` |
| `from myapp.legacy import *` | `0` | `"myapp.legacy"` | `("*",)` | `False` | `False` |
| `if TYPE_CHECKING: import dataclasses` | `0` | `"dataclasses"` | `()` | `True` | `False` |
| `if typing.TYPE_CHECKING: ... else: from myapp.db import connection` | `0` | `"myapp.db"` | `("connection",)` | `False` | `False` |
| `def run(): import pathlib` (or `async def run():`) | `0` | `"pathlib"` | `()` | `False` | `True` |

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_parse_resolve.py -k "all_import_forms"
```
Expected behavior: `test_parse_all_import_forms_contexts_and_broken_syntax` passes, checking all 8 import contexts above, dynamic import count `== 2`, and `has_syntax_error is True`.

### 5. What would break if we removed it
- If `else_clause` inherited `typing_only=True` from `if TYPE_CHECKING:`, runtime fallback imports inside `else:` would vanish from the dependency graph.
- If `lazy` imports were ignored completely instead of tagged `lazy=True`, hidden circular imports deferred inside functions would go undetected (`AR1` still catches them with lower confidence `0.70`).

### 6. Honest weaknesses
- `_is_type_checking_condition` only checks exact strings `"TYPE_CHECKING"` and `"typing.TYPE_CHECKING"`, missing `if t.TYPE_CHECKING:` (aliased `import typing as t`) or compound expressions like `if TYPE_CHECKING and sys.version_info >= ...`.
- Dynamic call counting only checks `"__import__"` and `"importlib.import_module"`, missing `from importlib import import_module; import_module("x")` or `importlib.__import__`.
- Imports inside `if sys.platform == ...:` are all included (including Windows-only branches on Linux).

### 7. Defense line
*"Our manual `tree-sitter` walker tags `if TYPE_CHECKING` consequences as `typing_only` while keeping `else` and `try/except` branches as runtime imports, flags function bodies including `async def` as `lazy`, and counts dynamic calls without ever guessing or running them."*

---

## 3. Syntax Tolerance, SHA-256 Parse Cache, and Safe File Reading (`parse.py`, lines 217–276)

### 1. In plain words + analogy
In almost every pull request, **95%+ of Python files are identical** between `base` and `head`. Re-parsing 500 identical files twice would waste time. `parse_python_bytes` computes the **SHA-256 hash** of the raw file bytes and stores `(imports, dynamic_imports, has_syntax_error)` in `_PARSE_CACHE` (capped at `10,000` entries). When `head` reads an unchanged file, it gets an instant cache hit!

Before any bytes are read, `parse_worktree_file(worktree_root, rel_path)` acts as a strict gatekeeper: it calls `safe_resolve_in_worktree`, rejects symlinks and non-regular files, and blocks any file over `MAX_FILE_BYTES` (`512 KB`).

```
parse_worktree_file(worktree_root, rel_path)
  |-- safe_resolve_in_worktree()  --> rejects "..", "/abs", "-flag"
  |-- reject if symlink or not regular file
  |-- reject if size > MAX_FILE_BYTES (512 KB)
  v
read_bytes() -> sha256(source)
  |-- HIT in _PARSE_CACHE?  --> return cached tuple (0 tree-sitter work!)
  |-- MISS                  --> _PARSER.parse(source) -> _walk_ast(...)
                                -> cache up to 10,000 entries -> return ParsedFile
```

**Analogy:** Like a customs officer checking parcel size and return address first (`parse_worktree_file`), then checking the barcode (`sha256`): if the exact same sealed book was already scanned in `base`, skip the X-ray machine (`_PARSER.parse`) on `head`!

### 2. Why THIS project needs it
- **Performance (Spec §14):** A PR in `flask` or `pytest` parses hundreds of files twice (`base` and `head`); caching by content hash cuts parse work nearly in half.
- **Invariant 5 & Security (`02-security-sandbox.md`):** Bounds cache size (`10_000`) and file size (`512 KB`), and blocks symlink escapes.
- **Invariant 6:** Errors in one file (`SyntaxError` or unreadable symlink) return `(None, error_str)` or `has_syntax_error=True`, causing `status="partial"` rather than crashing `build_graph`.

### 3. The real code (`src/prreview/agents/dependency/parse.py`, lines 217–276)
```python
217: def parse_python_bytes(source: bytes, rel_path: str) -> ParsedFile:
218:     """Parse Python source bytes with tree-sitter, using an in-process SHA-256 cache."""
219:     digest = hashlib.sha256(source).hexdigest()
220:     cached = _PARSE_CACHE.get(digest)
221:     if cached is not None:
222:         imports_tuple, dyn_count, has_err = cached
223:         return ParsedFile(
224:             rel_path=rel_path,
225:             imports=imports_tuple,
226:             dynamic_imports=dyn_count,
227:             has_syntax_error=has_err,
228:         )
...
242:     has_err = tree.root_node.has_error
243: 
244:     if len(_PARSE_CACHE) >= _MAX_CACHE_ENTRIES:
245:         _PARSE_CACHE.clear()
246:     _PARSE_CACHE[digest] = (imports_tuple, dynamic_count[0], has_err)
```
- **Line 224:** Notice the cache stores `(imports_tuple, dyn_count, has_err)` *without* `rel_path`, and stamps the caller's `rel_path` when returning! So even if a file was **renamed** without changing its contents (`a.py` -> `b.py`), `b.py` still hits `a.py`'s cache entry (`test_parse_cache_hits_on_identical_sha256`, lines 77–88)!
- **Line 242:** `tree.root_node.has_error` is `True` if *any* syntax error occurred anywhere in the file, while valid import nodes remain intact.
- **Lines 244–245:** Prevents unbounded RAM growth across huge batch evaluations by clearing when `_MAX_CACHE_ENTRIES` (`10,000`) is hit.

```python
256: def parse_worktree_file(worktree_root: Path, rel_path: str) -> tuple[ParsedFile | None, str | None]:
258:     try:
259:         resolved = safe_resolve_in_worktree(worktree_root, rel_path)
260:     except IngestError as exc:
261:         return None, str(exc)
263:     if resolved.is_symlink():
264:         return None, f"Skipped symlink outside safe files: {rel_path}"
...
269:         size = resolved.stat().st_size
270:         if size > MAX_FILE_BYTES:
271:             return None, f"File exceeds MAX_FILE_BYTES ({size} > {MAX_FILE_BYTES}): {rel_path}"
```
Notice `parse_worktree_file` reuses `safe_resolve_in_worktree` and `MAX_FILE_BYTES` directly from `ingest.py` (zero duplicated security logic!).

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_parse_resolve.py -k "cache or symlink"
```
Expected behavior: `test_parse_cache_hits_on_identical_sha256` proves parsing `"b.py"` with identical bytes never calls `_walk_ast`, and `test_parse_worktree_file_blocks_escape_and_symlink` confirms `link.py` and `../outside.py` are blocked safely.

### 5. What would break if we removed it
- Without `parse_worktree_file`'s checks: `build_graph` reads **all** indexed files in `base` and `head` (not just files in `PRContext.changed_files`), so a hidden symlink to `/etc/passwd` or a 100 MB `.py` file committed in `base` could crash or stall the parser!
- Without `_PARSE_CACHE`: `base` and `head` would parse every unchanged file from scratch twice.

### 6. Honest weaknesses
- `_PARSE_CACHE` lives **in RAM per process**, so inside ephemeral Docker containers (`SANDBOX_MODE=docker`) it speeds up `base` vs `head` within one run (great!), but disappears when the container exits rather than persisting across multiple PR runs.
- Clearing the entire cache at `10,000` entries is a blunt reset compared to an LRU cache.

### 7. Defense line
*"Reusing `safe_resolve_in_worktree` and `MAX_FILE_BYTES` protects full-repo parsing against symlinks and huge files, while the SHA-256 content cache skips re-parsing unchanged files between `base` and `head`—even across renames."*

---

## Check Questions (Answers at the bottom)

1. Why does `parse.py` treat the `consequence` of `if TYPE_CHECKING:` as `typing_only=True`, while keeping any `else:` branch as `typing_only=False`?
2. Why does `ntype in ("function_definition", "lambda")` catch `async def` functions too, and why does `parse.py` only set `lazy=True` for the `"body"` child?
3. Why does `_PARSE_CACHE` store `(imports_tuple, dyn_count, has_err)` keyed by SHA-256 of the file's *bytes* rather than keying by `(rel_path, sha256)`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. At runtime, `typing.TYPE_CHECKING` is `False`, so Python skips the `if` (`consequence`) branch and only uses it for static type checkers (`mypy`). By contrast, the `else:` branch *does* execute at runtime, so its imports are real runtime dependencies.
2. In `tree-sitter-python==0.25.0`, `async def` parses as a `function_definition` node with an `"async"` keyword child rather than a separate node type. Setting `lazy=True` only on `"body"` ensures imports executed inside the function at call time are marked lazy, whereas expressions in the function signature/header (which run at definition time) are not.
3. Keying strictly by content SHA-256 allows identical files in `base` and `head`—and even renamed files whose contents didn't change (`a.py` -> `b.py`)—to get an immediate cache hit and simply stamp the new `rel_path` on the returned `ParsedFile`.

</details>

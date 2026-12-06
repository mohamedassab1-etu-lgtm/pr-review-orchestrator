# Part 02 — Data Contracts, Pydantic v2, `ReviewState`, and Finding IDs

Every piece of data moving through `prreview`—from Git ingestion, into the Docker sandbox, out of Ollama, across parallel LangGraph branches, and into the final report—passes through `src/prreview/schemas.py`. This part explains Pydantic v2 from zero, walks through every model and field, explains how LangGraph merges parallel results, and shows how deterministic finding IDs work.

---

## 1. Pydantic v2 from Zero (`BaseModel`, `Field`, `Literal`, Optional Fields, `default_factory`)

### 1. In plain words + analogy
In normal Python, **type hints** like `confidence: float` are just polite comments—Python still lets someone pass `"high"` or `999.0` without complaining. **Pydantic** (`BaseModel`) turns those type hints into **live runtime checks** when an object is created or parsed from JSON:
- **`BaseModel`**: a base class that automatically checks types, converts compatible values (or rejects bad ones with `ValidationError`), and gives `.model_dump()` (to `dict`) and `.model_validate_json()` (from JSON text).
- **`Literal[...]`**: restricts a field to an exact closed list of allowed values (like an enum).
- **`Field(...)`**: attaches extra numeric or length rules, such as `ge=0, le=1` (between `0` and `1`) or `min_length=1` (cannot be empty).
- **Optional fields (`int | None = None`)**: allow a value or `None` when omitted.
- **`Field(default_factory=list)`**: creates a *fresh* empty list for each new object, instead of sharing one global list across all objects (a classic Python bug).

**Analogy:** Plain Python `dict`s are like passing loose handwritten sticky notes between teammates. Pydantic `BaseModel` is an **airport luggage scanner + customs form**: if a required box is blank or a number is out of range, the gate refuses to let it board.

### 2. Why THIS project needs it
- **Design Invariant 7:** *"Typed contracts (pydantic v2) at every boundary."*
- **Design Invariant 2:** *"Every `Finding` has machine-checkable evidence (`evidence` min_length=1)."*
- **Design Invariant 4 & Security:** If an LLM hallucinates a weird category (`"AR99_magic"`) or forgets evidence, Pydantic rejects it immediately (`call_json` catches `ValidationError`).
- **Course link:** Ch. 1 (structured outputs) & Ch. 3 (validating untrusted tool/container JSON before trusting it).

### 3. The real code (`src/prreview/schemas.py`, lines 17–68)

```python
17: Severity = Literal["info", "low", "medium", "high", "critical"]
18: Category = Literal[
19:     "AR1_cycle",
20:     "AR2_layer_violation",
21:     "AR3_coupling",
22:     "AR4_blast_radius",
23:     "AR5_god_module",
24:     "AR6_bypass",
25:     "AR7_api_break",
26:     "AR8_new_infra_dep",
27:     "DEBT_complexity",
28:     "DEBT_duplication",
29:     "DEBT_untested",
30:     "DEBT_hotspot",
31:     "SEC_sast",
32:     "SEC_dependency",
33:     "SEC_secret",
34: ]
35: AgentName = Literal["dependency", "debt", "security"]
```
- **Lines 17–35:** Define three closed type aliases (`Severity`, `Category`, `AgentName`). Even though `AR5`, `AR7`, `AR8`, `DEBT_duplication`, `DEBT_hotspot`, and `SEC_dependency` are deferred in the 2-week plan (`docs/PROJECT_SPEC.md` §2), keeping them in `Category` keeps the schema stable.

```python
38: class Location(BaseModel):
39:     """Source file location for a finding."""
40: 
41:     path: str
42:     start_line: int | None = None
43:     end_line: int | None = None
44: 
45: 
46: class Evidence(BaseModel):
47:     """Machine-checkable fact supporting a finding (design invariant 2)."""
48: 
49:     tool: str  # "semgrep" | "networkx" | "lizard" | "osv" | ...
50:     kind: str  # "rule_match" | "edge_list" | "metric_delta" | ...
51:     data: dict[str, Any]  # raw machine-checkable payload (rule id, edges, numbers)
```
- **Lines 41–43 (`Location`):** `path` is required (`str`); `start_line` and `end_line` accept an `int` or `None` and default to `None` (useful for file-level findings like an import cycle).
- **Lines 49–51 (`Evidence`):** Records *which* deterministic tool found the fact (`tool`), *what shape* the fact has (`kind`), and the raw machine payload (`data`).

```python
54: class Finding(BaseModel):
55:     """Single review finding backed by at least one machine evidence item."""
56: 
57:     id: str  # stable hash of (category, location, key evidence)
58:     agent: AgentName
59:     category: Category
60:     title: str
61:     severity: Severity
62:     confidence: float = Field(ge=0, le=1)
63:     location: Location
64:     evidence: list[Evidence] = Field(min_length=1)
65:     explanation: str = ""
66:     suggestion: str | None = None
67:     introduced_by_pr: bool = True
```
- **Line 62:** `ge=0, le=1` enforces `0.0 <= confidence <= 1.0`. (`test_schemas.py` lines 94–107 tests `-0.01`, `1.01`, `2.0` fail.)
- **Line 64:** `Field(min_length=1)` makes `evidence=[]` raise `ValidationError`—enforcing Invariant 2 in code!
- **Lines 65–67:** Optional/defaulted fields: `explanation` starts empty (filled later by the LLM), `suggestion` can be `None`, and `introduced_by_pr` defaults to `True` (set to `False` for pre-existing context per Invariant 3).

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_schemas.py
```
And test Pydantic rejection directly in one line:
```bash
python -c 'from prreview.schemas import Finding, Location; Finding(id="x", agent="dependency", category="AR1_cycle", title="t", severity="high", confidence=0.9, location=Location(path="a.py"), evidence=[])'
```
Expected behavior: `pytest tests/test_schemas.py` passes all 9 test functions (`test_finding_without_evidence_rejected`, etc.), and the Python one-liner fails with `pydantic_core._pydantic_core.ValidationError: 1 validation error for Finding` mentioning `evidence` must have at least 1 item.

### 5. What would break if we removed it
If `Finding` were a plain Python `dict` or `@dataclass` without validation:
- An analyst or LLM could emit a `Finding` with `evidence=[]`, `confidence=5.0`, or `category="typo_AR1"`.
- That invalid object would crash the Synthesizer or score formula several steps later—or worse, slip an ungrounded finding into the final report.

### 6. Honest weaknesses
- **Form, not meaning** (`docs/PROJECT_SPEC.md` line 152): Pydantic checks that `evidence` has at least 1 `Evidence` item, *not* that `Evidence.data` actually proves the cycle or matches `Location.path`. That semantic check is the Verifier's job (Phase 4).
- `Evidence.data` is typed as `dict[str, Any]`, so Pydantic does not validate the inner keys of `data`.

---

## 2. Every Model in `schemas.py` (The Pipeline Data Flow)

### 1. In plain words + analogy
Think of `schemas.py` as the **complete set of standardized forms** for every stage of a PR review:

```
[Git Repo]
   |  (ingest.py)
   v
PRContext (changed_files, file_details: list[ChangedFile], skipped_files: list[SkippedFile])
   |  (plan.py - Phase 4)
   v
Plan (run: list[AgentName], skip_reasons, max_files_per_agent)
   |
   +--> Dependency Analyst ---> AgentReport (findings: list[Finding -> Location + Evidence])
   +--> Debt Detector      ---> AgentReport (...)
   +--> Security Reviewer  ---> AgentReport (...)
   |
   v  (merged into ReviewState.reports via operator.add)
Verifier + Synthesizer (Phase 4)
   |
   v
FinalReview (verdict, impact_score, summary, findings, analysts, cost)
```

**Analogy:** In a hospital, triage fills an intake form (`PRContext`), orders lab tests (`Plan`), each lab sends back a standardized result slip (`AgentReport` with `Finding` items), and the doctor hands you the final discharge summary (`FinalReview`).

### 2. Why THIS project needs it
- **Invariant 6 (Partial results):** `AgentReport.status` is `"ok" | "partial" | "failed"`, so a failed tool returns an empty or partial report with `errors` instead of raising out of the graph.
- **Invariant 4 (Code-computed verdict & score):** `FinalReview.impact_score` is constrained `0..100` (`ge=0, le=100`), and `verdict` is locked to 4 values.
- **Invariant 5 (Bounded runs):** `Plan.max_files_per_agent` is bounded `1..2000`.

### 3. The real code (`src/prreview/schemas.py`, lines 70–134)

#### A. `AgentReport` (lines 70–80) & `Plan` (lines 83–88)
```python
70: class AgentReport(BaseModel):
71:     """Output produced by one analyst node (supports partial/failed status per invariant 6)."""
72: 
73:     agent: AgentName
74:     status: Literal["ok", "partial", "failed"]
75:     findings: list[Finding] = Field(default_factory=list)
76:     metrics: dict[str, float] = Field(default_factory=dict)
77:     errors: list[str] = Field(default_factory=list)
78:     tokens_in: int = 0
79:     tokens_out: int = 0
80:     latency_s: float = 0.0
81: 
82: 
83: class Plan(BaseModel):
84:     """Execution plan choosing which analysts run and per-agent file budgets."""
85: 
86:     run: list[AgentName] = Field(min_length=1)
87:     skip_reasons: dict[AgentName, str] = Field(default_factory=dict)
88:     max_files_per_agent: int = Field(default=200, ge=1, le=2000)
```
- **`AgentReport` fields:**
  - `agent`: which of the 3 analysts produced it.
  - `status`: `"ok"`, `"partial"` (e.g., Semgrep missing, secret scan still ran), or `"failed"`.
  - `findings`: list of `Finding` objects (`default_factory=list` prevents shared mutable lists).
  - `metrics`: numeric stats like `{"sandboxed": 1.0, "edges_added": 2.0}`.
  - `errors`: human-readable error notes if something failed or timed out.
  - `tokens_in`, `tokens_out`, `latency_s`: cost & timing telemetry for traces and `FinalReview.cost`.
- **`Plan` fields:**
  - `run`: non-empty list (`min_length=1`) of agents to run (e.g. `["dependency", "debt", "security"]`).
  - `skip_reasons`: why any agent was skipped (e.g., docs-only PR).
  - `max_files_per_agent`: cap between `1` and `2000` (default `200`).

#### B. `ChangedFile`, `SkippedFile`, and `PRContext` (lines 91–122)
```python
 91: class ChangedFile(BaseModel):
 92:     """Metadata for a changed file collected during PR ingestion."""
 93: 
 94:     path: str
 95:     old_path: str | None = None
 96:     status: Literal["A", "M", "D", "R"]
 97:     category: Literal["source", "test", "config", "docs", "build"] = "source"
 98:     changed_ranges: list[tuple[int, int]] = Field(default_factory=list)
 99: 
100: 
101: class SkippedFile(BaseModel):
102:     """File excluded during ingestion filtering along with the skip reason."""
103: 
104:     path: str
105:     reason: str
106: 
107: 
108: class PRContext(BaseModel):
109:     """Normalized PR inputs and worktree paths produced by ingestion."""
110: 
111:     repo: str
112:     pr_number: int | None = None
113:     base_sha: str
114:     head_sha: str
115:     base_dir: str
116:     head_dir: str
117:     changed_files: list[str]
118:     languages: dict[str, int]
119:     title: str = ""  # UNTRUSTED
120:     description: str = ""  # UNTRUSTED
121:     file_details: list[ChangedFile] = Field(default_factory=list)
122:     skipped_files: list[SkippedFile] = Field(default_factory=list)
```
- **`ChangedFile` fields:**
  - `path`: file path in `head` (relative to repo root).
  - `old_path`: previous path if renamed (`status == "R"`), else `None`.
  - `status`: Git's single-letter code: `"A"` (added), `"M"` (modified), `"D"` (deleted), `"R"` (renamed).
  - `category`: `"source"`, `"test"`, `"config"`, `"docs"`, or `"build"`.
  - `changed_ranges`: list of `(start_line, end_line)` 1-based inclusive line intervals in `head`.
- **`SkippedFile` fields:** `path` and `reason` (e.g., `"binary"`, `"vendored"`, `"too_large"`, `"symlink_outside_worktree"`).
- **`PRContext` fields:**
  - `repo`, `pr_number` (`None` in local mode), `base_sha`, `head_sha`.
  - `base_dir`, `head_dir`: paths to the two checked-out worktrees.
  - `changed_files`: sorted list of included file paths.
  - `languages`: counts of changed files per detected language (e.g. `{"python": 2}`).
  - `title`, `description`: marked `# UNTRUSTED` because attackers control PR text.
  - `file_details`, `skipped_files`: full per-file metadata and excluded files.

> **Docs vs Code discrepancy alert!**
> In `docs/PROJECT_SPEC.md` (lines 114–115), `ChangedFile` was sketched with `status: Literal["added", "modified", "deleted", "renamed"]` and `category: Literal["source", "test", "config", "docs", "build", "other"]`.
> In the **actual code** (`schemas.py` lines 96–97), `status` uses Git's `"A" | "M" | "D" | "R"` and `category` drops `"other"` (verified by `test_changed_file_invalid_status_or_category_rejected` in `tests/test_schemas.py` lines 149–154). Also, `docs/PROJECT_SPEC.md` lines 99–101 wrote mutable defaults `= []` and `= {}`, whereas `schemas.py` properly uses `Field(default_factory=...)`.

#### C. `FinalReview` (lines 125–133)
```python
125: class FinalReview(BaseModel):
126:     """Final aggregated review with code-computed score and verdict (invariant 4)."""
127: 
128:     verdict: Literal["approve", "comment", "request_changes", "block"]
129:     impact_score: int = Field(ge=0, le=100)
130:     summary: str
131:     findings: list[Finding]
132:     analysts: dict[str, str]  # agent -> status
133:     cost: dict[str, float]  # tokens, usd estimate, seconds
```
- `verdict`: one of the 4 review outcomes computed by code.
- `impact_score`: integer `0` to `100` (`ge=0, le=100`).
- `summary`: short prose written by the Synthesizer (or deterministic template on the zero-token path).
- `findings`: final ranked, verified list of `Finding` objects.
- `analysts`: map like `{"dependency": "ok", "debt": "ok", "security": "partial"}`.
- `cost`: map like `{"tokens_in": 120.0, "tokens_out": 45.0, "seconds": 1.2}`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
python -c '
from prreview.schemas import PRContext
ctx = PRContext(repo="/tmp/r", base_sha="aaaa111", head_sha="bbbb222", base_dir="/tmp/b", head_dir="/tmp/h", changed_files=["a.py"], languages={"python": 1})
raw = ctx.model_dump_json()
print("JSON bytes:", len(raw))
print("Round-trip ok:", PRContext.model_validate_json(raw) == ctx)
'
```
Expected behavior: prints the JSON string byte length and `Round-trip ok: True`—demonstrating exact serialization and re-validation across process boundaries (like the Docker sandbox!).

### 5. What would break if we removed it
Without `PRContext` and `AgentReport`:
- `sandbox_entry.py` (inside Docker) and `sandbox.py` (on the host) would have no shared JSON contract. If a container returned `{"findings": "none"}` instead of a list, the host would crash deep inside the Synthesizer instead of rejecting it at the container boundary.

### 6. Honest weaknesses
- `FinalReview.analysts` is typed as `dict[str, str]` rather than `dict[AgentName, Literal["ok", "partial", "failed", "skipped"]]`, which is slightly looser than `AgentReport.status`.
- `PRContext.base_sha` and `head_sha` are plain `str` in `schemas.py` (SHA hex regex validation happens in `ingest.py`, not inside `PRContext` itself, which is why `cli.py` can pass `"0000000"` in `selftest`).

---

## 3. `ReviewState` (`TypedDict` and the `operator.add` Reducer)

### 1. In plain words + analogy
When LangGraph runs **three analysts in parallel** (Dependency, Debt, Security), all three need to write their `AgentReport` into the same shared `ReviewState` dictionary.
- **`TypedDict(..., total=False)`** defines a dictionary whose keys and value types are known to `mypy` (`pr`, `plan`, `reports`, `verified`, `loops`, `final`), while `total=False` means not every key has to exist at the very beginning (e.g., `final` does not exist during `ingest`).
- **`Annotated[list[AgentReport], operator.add]`** attaches a **reducer** (`operator.add`, which does `list_a + list_b`) to the `reports` key. Instead of one analyst overwriting another analyst's report, LangGraph *concatenates* `[report_dep] + [report_debt] + [report_sec]` into one 3-item list!

**Analogy:** Without a reducer, three workers share one whiteboard and each one **erases** the previous worker's sticky note when writing their own. With `operator.add`, they drop their slips into a **shared inbox tray** that stacks all three slips together.

### 2. Why THIS project needs it
- **Decision D2 & Spec §3/§5:** LangGraph runs `dependency`, `debt`, and `security` concurrently and joins them at `join` (`graph.add_edge(["dependency", "debt", "security"], "join")`).
- **Course link:** Ch. 5 (parallel fan-out / fan-in topology).

### 3. The real code (`src/prreview/schemas.py`, lines 136–144; `tests/test_schemas.py`, lines 225–227)

```python
# src/prreview/schemas.py
136: class ReviewState(TypedDict, total=False):
137:     """LangGraph shared workflow state across parallel analyst branches."""
138: 
139:     pr: PRContext
140:     plan: Plan
141:     reports: Annotated[list[AgentReport], operator.add]  # reducer for parallel branches
142:     verified: list[Finding]
143:     loops: int
144:     final: FinalReview
```
- **Line 136:** `total=False` lets the graph start with just `{"pr": ...}` and gradually populate `plan`, `reports`, `verified`, `loops`, and `final` as nodes finish.
- **Line 141:** `Annotated[T, metadata]` leaves the runtime Python type as `list[AgentReport]` while attaching `operator.add` as metadata. LangGraph reads that metadata via `get_type_hints(..., include_extras=True)`.

```python
# tests/test_schemas.py
225:     hints = get_type_hints(ReviewState, include_extras=True)
226:     assert Annotated[list[AgentReport], operator.add] == hints["reports"]
227:     assert operator.add in get_args(hints["reports"])
```
- **Lines 225–227:** Because LangGraph is not wired up until Phase 4, this unit test inspects `ReviewState`'s metadata directly right now so nobody accidentally deletes `Annotated[..., operator.add]`.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
python -c '
import operator
from typing import get_type_hints, get_args
from prreview.schemas import ReviewState
hints = get_type_hints(ReviewState, include_extras=True)
print("reports hint:", hints["reports"])
print("reducer:", get_args(hints["reports"])[1])
print("operator.add([1], [2]):", operator.add([1], [2]))
'
```
Expected behavior: prints the `Annotated[list[AgentReport], <built-in function add>]` hint, `<built-in function add>`, and `[1, 2]`.

### 5. What would break if we removed it
If line 141 were just `reports: list[AgentReport]`:
- When Dependency, Debt, and Security run in parallel and each returns `{"reports": [my_report]}`, LangGraph raises an `InvalidUpdateError` (concurrent updates to a single-value channel) or overwrites two of the three reports—silently dropping findings!

### 6. Honest weaknesses
- `TypedDict` is a **static type-checker hint only** (`mypy`), unlike Pydantic `BaseModel`: creating a plain dict `state = {"loops": "not-an-int"}` does not fail automatically unless a node validates it.
- Because `total=False` allows keys to be absent, Phase 4 nodes will need `.get(...)` or defensive checks when reading state keys.

---

## 4. `make_finding_id` (Canonical JSON, SHA-256, Why No `default=str`) & Its Tests

### 1. In plain words + analogy
Every finding needs a stable **`id`** so the Verifier, Synthesizer, and evaluation metrics can refer to the exact same finding across reruns. `make_finding_id` takes `(category, location, key_evidence)`, turns them into **canonical JSON** (sorted keys, no extra spaces), hashes it with **SHA-256** (a standard cryptographic fingerprint function), and keeps the first 16 hex characters: `"<category>:<16-hex-sha256>"`.

Why **NO `default=str`** in `json.dumps`? In Python, `json.dumps(..., default=str)` silently converts unknown types like `set({"a", "b"})` using `str(...)`. Wait—Python randomizes `set` iteration order on every Python process run! So `str({"a", "b"})` might be `"{'a', 'b'}"` today and `"{'b', 'a'}"` tomorrow, giving a **different hash** on rerun! Refusing `default=str` makes `json.dumps` immediately raise `TypeError` on a `set` so bugs are caught in tests.

**Analogy:** Making a finding ID is like taking a **digital fingerprint** of a passport: you always place the fields in alphabetical order before scanning, and if someone hands you an unsorted bag of loose letters (`set`), you reject it instead of guessing an order.

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** *"Deterministic outputs: sort collections before returning or serialising; stable ids via hashing (category + location + key evidence)."*
- **Design Invariant 2:** Verifier and Synthesizer track findings by `id`; evaluation measures rerun stability using **Jaccard similarity of finding-ID sets** (`docs/EVALUATION.md`).

```
(category, location, key_evidence)
   |
   v  _normalize_evidence_item() -> .model_dump() (keeps Python types like set!)
payload dict
   |
   v  json.dumps(payload, sort_keys=True, separators=(",", ":"))
canonical UTF-8 string  (raises TypeError if set or custom object!)
   |
   v  hashlib.sha256(...).hexdigest()[:16]
"<category>:<16 hex chars>"
```

### 3. The real code (`src/prreview/schemas.py`, lines 147–185; `tests/test_schemas.py`, lines 110–147)

```python
# src/prreview/schemas.py
147: def _normalize_evidence_item(item: Evidence | Any) -> Any:
148:     # Design note: use model_dump() in Python mode (not mode="json") so non-JSON types
149:     # such as `set` stay intact and trigger TypeError in json.dumps rather than
150:     # serializing in arbitrary iteration order.
151:     return item.model_dump() if isinstance(item, Evidence) else item
```
- **Lines 147–151:** Look at that subtle Design note! If we had called `item.model_dump(mode="json")`, Pydantic would quietly convert a `set` inside `Evidence.data` into a `list` in *arbitrary hash order*. Calling `item.model_dump()` (Python mode) preserves any accidental `set` so `json.dumps` catches it loudly!

```python
154: def make_finding_id(
155:     category: Category,
156:     location: Location,
157:     key_evidence: Sequence[Evidence] | Mapping[str, Any],
158: ) -> str:
...
172:     evidence_payload: Any
173:     if isinstance(key_evidence, Mapping):
174:         evidence_payload = dict(key_evidence)
175:     else:
176:         evidence_payload = [_normalize_evidence_item(item) for item in key_evidence]
177: 
178:     payload = {
179:         "category": category,
180:         "location": location.model_dump(),
181:         "evidence": evidence_payload,
182:     }
183:     canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
184:     digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
185:     return f"{category}:{digest}"
```
- **Lines 172–176:** Supports passing either a `Sequence[Evidence]` (list/tuple of `Evidence`) or a `Mapping[str, Any]` (a compact dict of key facts).
- **Line 183:** `sort_keys=True` sorts all dictionary keys alphabetically (even nested dicts inside `data`!), and `separators=(",", ":")` strips whitespace so formatting differences never change the hash. No `default=str`!
- **Lines 184–185:** Computes the SHA-256 hex digest, slices the first 16 hex chars (64 bits), and prefixes `category:` so an ID is human-readable at a glance (e.g. `AR1_cycle:9f3a...`).

Look at how `tests/test_schemas.py` verifies all three invariants of `make_finding_id`:
```python
110: def test_finding_id_deterministic_and_dict_order_independent() -> None:
...
115:         data={"z": 1, "a": {"second": 2, "first": 1}, "edges": [["a", "b"], ["b", "a"]]},
...
120:         data={"a": {"first": 1, "second": 2}, "edges": [["a", "b"], ["b", "a"]], "z": 1},
...
125:     assert id1 == id2
...
129:     assert make_finding_id("AR1_cycle", other_loc, [ev1]) != id1
130:     assert make_finding_id("AR6_bypass", loc, [ev1]) != id1
...
141: def test_finding_id_rejects_set_with_type_error() -> None:
142:     loc = Location(path="src/myapp/api/routes.py", start_line=12)
143:     ev_set = Evidence(tool="networkx", kind="nodes", data={"nodes": {"a", "b"}})
144: 
145:     with pytest.raises(TypeError):
146:         make_finding_id("AR3_coupling", loc, [ev_set])
```
- **Lines 110–130:** Proves dict key order (`"z"` before `"a"` vs `"a"` before `"z"`) gives the exact same ID, while changing `start_line` or `category` gives a different ID.
- **Lines 133–138:** Proves `tuple` and `list` hash identically (JSON turns both into arrays).
- **Lines 141–146:** Proves passing a `set` raises `TypeError` instead of silently producing unstable hashes.

### 4. Try it
Run this pure-Python demo showing canonical JSON sorting:
```bash
python3 -c 'import hashlib, json; a = json.dumps({"z": 1, "a": 2}, sort_keys=True, separators=(",", ":")); b = json.dumps({"a": 2, "z": 1}, sort_keys=True, separators=(",", ":")); print(a); print(hashlib.sha256(a.encode()).hexdigest()[:16] == hashlib.sha256(b.encode()).hexdigest()[:16])'
```
Observed output:
```text
{"a":2,"z":1}
True
```
Now confirm `json.dumps` without `default=str` rejects a `set`:
```bash
python3 -c 'import json; json.dumps({"nodes": {"a", "b"}}, sort_keys=True)'
```
Expected behavior: raises `TypeError: Object of type set is not JSON serializable`.

### 5. What would break if we removed it
If finding IDs used random UUIDs (`uuid4()`) or `"f1", "f2"` counters:
- Running the same PR twice would produce completely different IDs, making Jaccard stability `0.0`.
- If `Debt` crashed on one run, `Security`'s findings would shift from `f2` to `f1`, breaking caches, deduplication, and the Verifier's ID matching.

### 6. Honest weaknesses
- Because `location` (including `start_line` and `end_line`) is hashed into the ID, adding 2 blank lines above a function in a new commit changes the finding's `id` (which is why Semgrep baseline matching in Phase 3 uses *normalised code fingerprints* rather than line numbers!).
- `json.dumps` still depends on **list** order—if an analyst forgets to sort `edges` before calling `make_finding_id`, `[e1, e2]` and `[e2, e1]` will produce different IDs.
- Truncating SHA-256 to 16 hex chars (64 bits) is plenty for thousands of findings per PR, though theoretically narrower than full 256 bits.

---

## Check Questions (Answers at the bottom)

1. Why does `Finding` define `evidence: list[Evidence] = Field(min_length=1)`, and why is Pydantic validation alone *not* enough to guarantee a finding is true?
2. What would go wrong in LangGraph if `ReviewState.reports` were declared as `list[AgentReport]` instead of `Annotated[list[AgentReport], operator.add]`?
3. Why did the author deliberately use `item.model_dump()` (Python mode) instead of `item.model_dump(mode="json")` inside `_normalize_evidence_item`, and omit `default=str` in `json.dumps`?

---

<details>
<summary>Answers to Check Questions (try answering before opening!)</summary>

1. `Field(min_length=1)` enforces Design Invariant 2 at runtime: nobody can construct a `Finding` with an empty `evidence=[]` list. However, Pydantic only checks **shape/types**, not **truth**—it cannot know whether the `Evidence.data` dictionary actually matches the source code or proves a cycle; checking meaning is the job of deterministic tools and the Verifier (Phase 4).
2. During parallel fan-out, the three analysts (Dependency, Debt, Security) finish independently and return updates to `reports`. Without the `operator.add` reducer, LangGraph would fail on conflicting parallel writes or overwrite earlier reports instead of combining all three into one list.
3. `item.model_dump()` preserves non-JSON Python types like `set` instead of letting Pydantic's `mode="json"` convert a `set` into a `list` in random iteration order. Omitting `default=str` in `json.dumps` then guarantees a loud `TypeError` if any caller accidentally passes a `set` (or other non-deterministic type), protecting deterministic finding IDs.

</details>

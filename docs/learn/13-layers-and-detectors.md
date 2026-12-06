# Part 13 — `architecture.yaml`, Layer Rules, and All Five Detectors (`layers.py`)

Once `metrics.py` has built the base and head dependency graphs and computed `GraphDelta`, `src/prreview/agents/dependency/layers.py` turns those numbers into validated architectural findings (`AR1`, `AR2`, `AR6`, `AR3`, `AR4`). This part explains `architecture.yaml`, YAML security, why config comes from `base`, each detector's exact math, and deterministic sorting.

---

## 1. `architecture.yaml`, Strict Pydantic Config, `yaml.safe_load`, and Base-Only Config

### 1. In plain words + analogy
**YAML** is a human-friendly configuration format using indentation and colons (`key: value`). Each analysed repository can place an `architecture.yaml` at its root declaring four things:
1. `source_roots`: where Python packages live (e.g. `["src"]`).
2. `layers`: ordered **top -> bottom** (`interface`, `application`, `domain`, `infrastructure`). Rule: **a layer may import itself and layers below it, never layers above it.**
3. `forbidden`: extra banned edges (e.g., `from: "*"`, `to: ["myapp.legacy"]`).
4. `thresholds`: numeric limits for `AR3` (`max_new_fanout: 8`, `max_new_fanin: 10`, `instability_shift: 0.25`) and `AR4` (`max_blast_radius_ratio: 0.30`).

Four critical safety rules protect `load_architecture_config`:
- **`extra="forbid"` (`ConfigDict`):** If someone misspells `threshlds:` instead of `thresholds:`, Pydantic raises an error immediately instead of silently ignoring the typo!
- **`yaml.safe_load` (never `yaml.load`):** PyYAML's unsafe `yaml.load` allows special tags like `!!python/object/apply:os.system ["rm -rf ..."]`—meaning *just reading* a PR's YAML file could execute attacker commands! `yaml.safe_load` permits only plain strings, numbers, lists, and dicts.
- **Longest-prefix `layer_index`:** If layer A claims `"myapp.services"` and layer B claims `"myapp.services.db"`, `"myapp.services.db.pool"` picks the *longest* matching prefix (`"myapp.services.db"`), regardless of list order.
- **Base-only config + Degraded mode:** `analyze_dependencies` loads `<base_dir>/architecture.yaml`, **never** `<head_dir>/architecture.yaml`! Why? An attacker could open a PR that empties `head/architecture.yaml` (`layers: []`) to hide an upward violation they added in the same PR! And if `base` has no `architecture.yaml` at all, `degraded_mode = True` skips `AR2`/`AR6` while still running `AR1`, `AR3`, and `AR4`.

**Analogy:** `architecture.yaml` is the **city zoning law**. You must read the *existing law book* from city hall (`base_dir`), never let a builder bring their own rewritten rulebook (`head_dir`) to justify an illegal basement-to-penthouse pipe!

### 2. Why THIS project needs it
- **Decision D6 & Security (`02-security-sandbox.md`):** Repository files are untrusted; `yaml.safe_load`, `extra="forbid"`, and reading config from `base_dir` neutralize YAML code execution, silent typos, and rule-tampering attacks.
- **Course link:** Ch. 3 (untrusted configuration as an attack surface).

### 3. The real code (`src/prreview/agents/dependency/layers.py`, lines 35–123; `agent.py`, lines 32–42)

```python
# src/prreview/agents/dependency/layers.py
38:     model_config = ConfigDict(extra="forbid")
...
47:     model_config = ConfigDict(extra="forbid", populate_by_name=True)
49:     source: str | list[str] = Field(alias="from")
...
59:     max_new_fanout: int = Field(default=8, gt=0)
60:     max_new_fanin: int = Field(default=10, gt=0)
61:     max_blast_radius_ratio: float = Field(default=0.30, gt=0.0, le=1.0)
62:     instability_shift: float = Field(default=0.25, gt=0.0, le=1.0)
...
84:         loaded = yaml.safe_load(raw_text)
```
- **Line 49 (`Field(alias="from")`):** Because `from` is a reserved Python keyword (`from x import y`), the Python field is named `source` while accepting `"from"` in YAML (`populate_by_name=True` lets tests use either `source=` or `from=`).
- **Lines 59–62:** `gt=0` rejects `0` or negative thresholds (`test_config_validation_rejects_typos_and_non_positive_thresholds`).
- **Lines 111–122 (`layer_index`):** Tracks `(len(prefix), idx, layer.name)` and returns the highest `len(prefix)` match, or `None` if unlayered.

```python
# src/prreview/agents/dependency/agent.py
32:     degraded_mode = False
33:     if config_path is not None:
34:         config = load_architecture_config(config_path)
35:     else:
36:         default_cfg = base_dir / "architecture.yaml"
37:         if default_cfg.is_file():
38:             config = load_architecture_config(default_cfg)
39:         else:
40:             config = ArchitectureConfig()
41:             degraded_mode = True
```
Look at line 36: `default_cfg = base_dir / "architecture.yaml"`—never `head_dir`!

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_layers_agent.py -k "config or longest_matching"
```
Expected behavior: confirms typos (`threshlds`) and `0` thresholds fail validation, `layer_index` picks the longest prefix, and modifying `head/architecture.yaml` to `layers: []` does NOT hide `AR2`.

### 5. What would break if we removed it
- Without `yaml.safe_load`: opening a PR with a crafted `!!python/object/apply:...` tag in `architecture.yaml` runs arbitrary commands.
- Without reading from `base_dir`: any PR can silence all layer violations simply by clearing `layers: []` in `head`.

### 6. Honest weaknesses
- If a legitimate PR *intentionally* adds a brand-new architectural layer to `architecture.yaml`, reading only `base` won't know about that new layer until the PR merges (unless the reviewer passes `--config`).
- `load_architecture_config` uses `path.read_text()` directly without an explicit file-size cap (unlike `parse_worktree_file`), assuming `architecture.yaml` is small.

### 7. Defense line
*"We parse `architecture.yaml` with `yaml.safe_load` and Pydantic `extra='forbid'`, always load it from `base` (never `head`) so a PR cannot erase its own rules, and fall back to degraded mode (`AR1`/`AR3`/`AR4` only) when no config exists."*

---

## 2. The Five Detectors (`AR1`, `AR2`, `AR6`, `AR3`, `AR4`)

### 1. In plain words + exact rules
Here is the exact behavior, severity, and confidence of every detector in `layers.py`:

1. **`AR1_cycle` (`_detect_cycles`, lines 136–199):**
   - **Rule:** Groups `graph_delta.new_cycles` by sorted `cycle_nodes` -> emits **one finding per distinct cycle** (even if 2 added edges form the same loop).
   - **Package-init cycle (`_is_package_init_cycle`):** True if every node in the cycle sits inside one package `pkg` that is itself part of the cycle (e.g., `myapp.services` <-> `myapp.services.orders`). Common in Python `__init__.py` re-exports -> `severity = "medium"`, `confidence = 0.70`.
   - **Severity:** `"high"` if the cycle crosses packages or layers (`len(packages) > 1 or len(layer_ids) > 1`), else `"medium"` (and always `"medium"` if `is_pkg_init`).
   - **Confidence:** starts at `0.95`; drops to `0.70` if `is_pkg_init` or if any edge in the cycle is `lazy=True`.

2. **`AR2_layer_violation` (`_detect_layer_and_bypass`, lines 202–245):**
   - **Rule (only on `graph_delta.added`, skipped in degraded mode):** Triggers if:
     - **Upward edge:** `lu is not None and lv is not None and lu[0] > lv[0]` (lower layer imports upper layer, e.g. `domain` index 2 -> `services` index 1), **OR**
     - **Forbidden rule match:** `u` matches `rule.source` and `v` matches `rule.to`—**with the legacy-to-legacy exception**: if `u` *already* matches `rule.to` (`_matches_pattern(u, rule.to)`), the rule is skipped (`legacy.a -> legacy.b` is allowed!).
   - **Edges without a layer (`lu is None` or `lv is None`):** cannot trigger upward violations or bypasses, though a matching `forbidden` rule (like `api -> experimental`) still triggers `AR2`!
   - **Severity / Confidence:** `"high"` / `0.95`.

3. **`AR6_bypass` (`_detect_layer_and_bypass`, lines 247–273):**
   - **Rule:** Checked only when `AR2` did not fire (`continue`). Triggers on a newly added **downward** edge where `lv[0] - lu[0] >= 2` (skips at least 1 intermediate layer, e.g., `interface` [0] -> `infrastructure` [3], skipping `["application", "domain"]`).
   - **Severity / Confidence:** `"high"` / `0.95`.

4. **`AR3_coupling` (`_detect_coupling`, lines 277–350):**
   - **Rule:** For every module `mod` touched by `added` or `removed` edges (that exists in `head`), checks 3 conditions:
     - `new_fanout > max_new_fanout` (default `8`)
     - `new_fanin > max_new_fanin` (default `10`)
     - `instability_shift`: `abs(i_head - i_base) > instability_shift` (default `0.25`) — **ONLY if `mod` existed in `base` AND `changed_edges >= 3`** (`MIN_EDGES_FOR_INSTABILITY_SHIFT = 3`). Why? Adding 1 edge to a brand-new or tiny module jumps `I` from `0.0` to `1.0` (`delta = 1.0`), which would be pure noise!
   - **Severity / Confidence:** `"medium"` / `0.85`.

5. **`AR4_blast_radius` (`_detect_blast_radius`, lines 353–393):**
   - **Rule:** If `changed_modules` is empty (tests-only or docs-only PR) or `total_modules == 0`, returns `[], 0.0`. Otherwise computes `ratio = len(blast_radius(g_head, changed_modules)) / total_modules`. If `ratio > max_blast_radius_ratio` (default `0.30`), emits 1 finding.
   - **Severity / Confidence:** **`"high"` if `ratio >= 0.6` (`HIGH_BLAST_RATIO`), else `"medium"`**; confidence `0.85`.

> **Docs vs Code note:** `docs/PROJECT_SPEC.md` §7 does not mention the legacy-to-legacy exception (`if _matches_pattern(u, rule.to): continue`) or the exact `>= 3` edge guard on instability shift and `0.6` cutoff on `AR4` severity—those practical guards were engineered and tested in `layers.py` to prevent false positives!

### 2. Why THIS project needs it
- **Invariant 1 & D5:** Every single detector threshold, confidence penalty, and severity rule lives in clean, deterministic Python code.

### 3. The real code (`src/prreview/agents/dependency/layers.py`, lines 217–250, 305–318, 363–369)
```python
217:         forbidden_reasons: list[str] = []
218:         for rule in config.forbidden:
219:             # Source already matching `to` prefix (e.g. legacy -> legacy) is never a violation.
220:             if _matches_pattern(u, rule.to):
221:                 continue
222:             if _matches_pattern(u, rule.source) and _matches_pattern(v, rule.to):
223:                 forbidden_reasons.append(rule.reason or "forbidden dependency")
```
```python
305:         i_delta = (
306:             abs(i_head - i_base)
307:             if (in_base and i_base is not None and changed_edges >= MIN_EDGES_FOR_INSTABILITY_SHIFT)
308:             else 0.0
309:         )
```
```python
363:     dependents = sorted(blast_radius(g_head, changed_modules))
364:     ratio = len(dependents) / total_modules
365:     if ratio <= thresholds.max_blast_radius_ratio:
366:         return [], ratio
367: 
368:     severity: Severity = SEVERITY_AR4_HIGH if ratio >= HIGH_BLAST_RATIO else SEVERITY_AR4_MEDIUM
```

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_layers_agent.py -k "legacy or package_init or ar3"
```
Expected behavior: verifies legacy-to-legacy is allowed, `api -> experimental` triggers forbidden `AR2`, a mutual package-init cycle with a lazy edge deduplicates to 1 `AR1` finding at `confidence=0.70`, and `AR3` + `AR6` + `AR4` fire together cleanly.

### 5. What would break if we removed it
- Remove `changed_edges >= 3` on `instability_shift`: adding 1 import to any existing leaf file with 0 edges jumps `I` from `0.0` to `1.0`, flooding normal PRs with `AR3` false positives.
- Remove legacy-to-legacy exception: refactoring inside `myapp.legacy` (`legacy.a -> legacy.b`) would falsely trigger `AR2`.

### 6. Honest weaknesses
- `AR4` emits a finding even when `edges_added == 0`—simply editing a comment or fixing a 1-line bug inside a widely imported module triggers `AR4` (we will examine this directly on SWE-bench in Part 14!).
- `AR1` lowers confidence (`0.70`) for lazy/package-init cycles, but does *not* filter them out.

### 7. Defense line
*"Each detector encodes practical engineering safeguards—like deduplicating cycles, exempting legacy-to-legacy edges, and requiring at least 3 changed edges before flagging instability shifts—so deterministic rules stay high-signal."*

---

## 3. Building `Finding`s, Relative Paths, and Deterministic Sorting

### 1. In plain words + analogy
Every detector builds a `Finding` with:
- **`Evidence(tool="networkx", kind=..., data=...)`:** exact machine payload (`cycle`, `layer_violation`, `layer_bypass`, or `metric_delta`).
- **Relative `Location.path`:** always uses `head_index.module_to_relpath[mod]` (like `"src/myapp/services/orders.py"`), **never** `/home/mohamed/...` or `/work/head/...`!
- **`make_finding_id(...)`:** deterministic SHA-256 ID (for `AR1`, hashed on sorted `cycle_nodes` + `location` so witness rotation never changes the ID).
- **Deterministic sorting (`layers.py` line 416):** `findings.sort(key=lambda f: (f.category, f.location.path, f.location.start_line or 0, f.id))`.

Why do relative paths and sorting matter so much? Because:
1. Unit tests can compare `r1.model_dump_json() == r2.model_dump_json()`.
2. `docker` mode (`/work/head/...`) and `none` mode (`/home/mohamed/prreview-work/...`) produce **byte-for-byte identical findings** (`test_dependency_toy_repo.py` line 178!).
3. Evaluation's **stability metric** (Jaccard of finding IDs across reruns) stays 100% consistent.

**Analogy:** Like printing standardized library catalog cards that always use the book's call number (`src/myapp/...`), never *"the copy sitting on table #4 in Room B"* (`/work/head/...`), and always filing them alphabetically.

### 2. Why THIS project needs it
- **Coding standard (`.agents/rules/03-coding-standards.md`):** Deterministic sorted outputs and stable hashed IDs.
- **Docker parity (`test_dependency_toy_repo.py` line 178):** Guarantees sandboxed and unsandboxed runs match identically.

### 3. The real code (`src/prreview/agents/dependency/layers.py`, lines 185–197, 416–417)
```python
185:         evidence = [Evidence(tool="networkx", kind="cycle", data=ev_data)]
186:         id_ev = [Evidence(tool="networkx", kind="cycle", data={"cycle_nodes": list(node_key)})]
187:         findings.append(
188:             Finding(
189:                 id=make_finding_id("AR1_cycle", loc, id_ev),
...
416:     findings.sort(key=lambda f: (f.category, f.location.path, f.location.start_line or 0, f.id))
417:     return findings, max_blast_ratio
```
Notice `Location.path` uses `head_index.module_to_relpath[...]`, which stores POSIX paths relative to the worktree root—no leading `/`, no host directories.

### 4. Try it
```bash
source ~/.venvs/prreview/bin/activate
pytest tests/test_dependency_layers_agent.py -k "deterministic_json or ar4_high_vs_medium"
```
Expected behavior: proves two runs produce identical JSON (`r1.model_dump_json() == r2.model_dump_json()`) and `location.path` never starts with `"/"`.

### 5. What would break if we removed it
If `Location.path` held the absolute worktree path (`/work/head/src/...` vs `/tmp/pytest.../src/...`):
- Every finding ID (`make_finding_id`) would change between Docker and host mode, and change on every temporary directory run!

### 6. Honest weaknesses
- `AR3` and `AR4` set `Location(path=...)` at file level (`start_line=None`) because coupling/blast radius are module-wide metrics rather than a single import line.

### 7. Defense line
*"Every finding uses worktree-relative POSIX paths, `tool='networkx'` evidence, and total deterministic sorting so Docker mode, host mode, and repeated runs produce byte-identical JSON."*

---

## 4. Do-It-by-Hand Exercise (Answers at the End!)

Given this `architecture.yaml`:
```yaml
layers:
  - {name: interface,      modules: ["app.api"]}        # index 0
  - {name: application,    modules: ["app.services"]}   # index 1
  - {name: domain,         modules: ["app.domain"]}     # index 2
  - {name: infrastructure, modules: ["app.db"]}         # index 3
forbidden:
  - {from: "*", to: ["app.legacy"], reason: "no legacy"}
```

Classify each of these **4 newly added edges** as **`OK`**, **`AR2`**, or **`AR6`** (and explain why):
1. `app.services.orders -> app.domain.models`
2. `app.domain.pricing -> app.services.billing`
3. `app.api.routes -> app.db.repo`
4. `app.legacy.a -> app.legacy.b`

---

## Check Questions (Answers at the bottom)

1. Why must `analyze_dependencies` load `architecture.yaml` from `base_dir` instead of `head_dir`?
2. Why does `_detect_coupling` require `changed_edges >= 3` and `in_base` before triggering `instability_shift`?
3. Why does `layers.py` store worktree-relative paths (`src/myapp/...`) in `Location.path` rather than full resolved filesystem paths?

---

<details>
<summary>Answers to Do-It-by-Hand Exercise & Check Questions</summary>

### Do-It-by-Hand Exercise Answers
1. **`app.services.orders -> app.domain.models`:** **`OK`** (`application` [1] -> `domain` [2]: `lu <= lv` and gap `2 - 1 = 1`, adjacent downward layer).
2. **`app.domain.pricing -> app.services.billing`:** **`AR2_layer_violation`** (`domain` [2] -> `application` [1]: `lu > lv`, upward dependency).
3. **`app.api.routes -> app.db.repo`:** **`AR6_bypass`** (`interface` [0] -> `infrastructure` [3]: `3 - 0 = 3 >= 2`, downward shortcut skipping `["application", "domain"]`).
4. **`app.legacy.a -> app.legacy.b`:** **`OK`** (the source `app.legacy.a` matches `rule.to = ["app.legacy"]`, so the legacy-to-legacy exception skips the forbidden rule, and neither node has a layer).

### Check Question Answers
1. To prevent rule-tampering attacks: an untrusted PR could edit `head/architecture.yaml` to set `layers: []` or loosen thresholds in order to hide architectural violations introduced in the same PR.
2. Small or brand-new modules with few edges jump dramatically in Martin instability (`I = Ce / (Ca + Ce)`) when just 1 edge is added (e.g., `0.0 -> 1.0`). Requiring `in_base` and `changed_edges >= 3` avoids noisy `AR3` alerts on trivial edits.
3. Because `make_finding_id` hashes `Location.path`, using relative POSIX paths guarantees identical finding IDs and JSON output regardless of whether analysis ran in `/work/head` (Docker) or a temporary host worktree (`--mode none`).

</details>

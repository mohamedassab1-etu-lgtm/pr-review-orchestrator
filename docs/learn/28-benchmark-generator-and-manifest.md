# Part 28 — The Injection Benchmark Generator, Manifest, and Stratified Hosts (`eval/make_injections.py`)

In Part 27, we saw *why* an independent oracle (`eval/oracle.py`) is needed to guarantee unambiguous ground-truth labels. In this part, we open **`eval/make_injections.py`** and **`eval/datasets/injection_manifest.json`** at commit `0ff688d` to see how 48 deterministic benchmark examples (across 4 repositories, 11 example kinds, and a balanced 24/24 DEV/TEST split) are constructed without circularity.

> **Important safety reminder:** Never run `eval/make_injections.py` (even `--rebuild`) while benchmark runs are active—it creates Git branches inside `data/repos/`! Always read committed snapshots safely via `git show 0ff688d:...`.

---

## 1. Host Repositories, Minimal Layer Configs, and Deterministic Git Commits

### 1. In plain words + analogy
To avoid building a benchmark purely on a synthetic toy app, `generate_benchmark()` (`eval/make_injections.py`, lines 626–646) builds mutations across **four host repositories**:
- **`toy`** (`myapp`, generated deterministically in `data/repos/toy_host`) — **10 examples**
- **`pallets/flask`** (real Python web framework at a SWE-bench base SHA) — **16 examples**
- **`psf/requests`** (real Python HTTP library) — **11 examples**
- **`mwaskom/seaborn`** (real Python plotting library) — **11 examples**

Real open-source projects don't come with an `architecture.yaml`, so we wrote minimal **4-layer configs** (`interface` → `application` → `domain` → `infrastructure`) under `eval/datasets/arch/{flask,requests,seaborn,toy}.yaml`. *Honest meaning:* those 4-layer partitions represent a clean top-down architectural model defined for evaluation—not official rules enforced by the Flask or Seaborn maintainers!

**How one commit stays byte-identical (`_create_deterministic_branch_commit`, lines 315–359):**
Instead of checking out a branch and running `git commit` (which uses today's timestamp and your local git user), `make_injections.py` uses **low-level Git plumbing** (`hash-object -w`, a temporary `GIT_INDEX_FILE`, `read-tree`, `update-index`, `write-tree`, `commit-tree`, and `update-ref refs/heads/inj/<id>`) with frozen environment variables:
- `GIT_AUTHOR_NAME` / `GIT_COMMITTER_NAME = "Benchmark Generator"`
- `GIT_AUTHOR_DATE` / `GIT_COMMITTER_DATE = "2026-12-01T12:00:00Z"`

Because Git's SHA-1 hash depends only on tree bytes, parent SHA, message, author, and timestamps, re-running `--rebuild` reproduces the **exact same 40-character commit SHA** every time!

**Analogy:** A coin mint (`git commit-tree`) stamping commemorative tokens with a fixed date (`2026-12-01T12:00:00Z`) and fixed serial stamp (`inj/<id>`), creating `inj/...` branches directly inside the vault without ever disturbing the repo's active checkout.

### 2. Why THIS project needs it
- **Invariant & Reproducibility (D7):** Anyone cloning the project and running `--rebuild` gets the identical commit hashes (`test_rebuild_recreates_identical_shas_on_3_examples`) without any working-tree side effects.

### 3. The real code (`eval/make_injections.py`, lines 258–268, 339–357)
```python
 47: FIXED_AUTHOR_NAME = "Benchmark Generator"
 48: FIXED_AUTHOR_EMAIL = "bench@example.invalid"
 49: FIXED_COMMIT_DATE = "2026-12-01T12:00:00Z"
...
339:     try:
340:         _run_git(repo_dir, ["read-tree", base_sha], extra_env=idx_env)
341:         _run_git(repo_dir, ["update-index", "--cacheinfo", f"100644,{blob_sha},{rel_path}"], extra_env=idx_env)
342:         tree_sha = _run_git(repo_dir, ["write-tree"], extra_env=idx_env).decode("utf-8").strip()
347:         commit_sha = _run_git(repo_dir, ["commit-tree", tree_sha, "-p", base_sha, "-m", message], extra_env=idx_env)...
356:         _run_git(repo_dir, ["update-ref", f"refs/heads/{branch_name}", commit_sha])
```
Lines `340–356` mutate only a throwaway index file in `/tmp` (`GIT_INDEX_FILE`), leaving the real `.git/index` and working directory completely untouched.

### 4. Try it
```bash
git show 0ff688d:eval/datasets/arch/flask.yaml
```
Expected output: prints the 4 minimal layers for Flask (`interface`, `application`, `domain`, `infrastructure`) and the default thresholds.

### 5. What would break if we removed it
Using ordinary `git checkout -b` + `git commit` with current wall-clock time would produce brand-new SHAs on every machine, making `injection_manifest.json` non-reproducible and breaking `--rebuild` verification.

### 6. Honest weaknesses
- Real hosts (`flask`, `requests`, `seaborn`) rely on our hand-built 4-layer YAML files rather than upstream architecture docs—if a module sits outside those listed prefixes, layer detectors ignore it.
- Writing `inj/*` branches writes Git objects directly inside `data/repos/` clones on disk.

### 7. Defense line
*"`make_injections.py` uses Git plumbing with fixed author metadata and `2026-12-01T12:00:00Z` timestamps so every `inj/<id>` commit recreates byte-identical SHAs across machines, paired with documented 4-layer YAML models on real SWE-bench base commits."*

---

## 2. Seeded Resampling, Templates, Neutral Controls, and Gold PRs

### 1. In plain words + analogy
How does `generate_benchmark(seed=42)` select concrete injections from candidate modules (`lines 503–561`, `718–1028`)?
1. **Structural positives (`AR1`, `AR2`, `AR6`, `AR3`):**
   - `_build_candidates()` finds eligible `(u, targets)` pairs using the oracle's own `ast` graph (`has_path`, layer indices).
   - **`_pick_and_verify_structural()` shuffles with `random.Random(42)` and sorts by lowest blast-radius ratio (`len(nx.ancestors)` first)**—preferring peripheral leaf modules so an `AR1` or `AR2` injection doesn't accidentally fire noisy hub alerts!
   - For each candidate, it clones the worktree to `/tmp`, runs `verify_mutation()`, and **resamples** (tries the next candidate) whenever the oracle rejects it!
2. **Security templates (`_build_sec_templates`, lines 85–255):**
   - `3` rule-matching `SEC_sast` (`sast_sql_concat`, `sast_subprocess_shell`, `sast_yaml_load`).
   - **`2` intentional circularity controls (`40%`):** `ctrl_sast_aliased_subprocess` (`from subprocess import run as exec_cmd`) on `seaborn` (`test`) and `ctrl_sast_os_popen` (`with os.popen(...)`) on `flask` (`dev`), which our 8 Semgrep rules deliberately do **not** match!
   - `3` `SEC_secret`: `2` AWS keys + `1` RSA private key built by concatenating two string halves (never storing a contiguous AWS literal in source code!).
3. **Neutral controls (`12`) + Gold PRs (`8`):**
   - **`ctrl_rename_var` (`3`):** uses Python's `tokenize` module (`lines 436–500`) to safely rename one pure local variable (`x -> x_local`) without touching attributes, keywords, or globals.
   - **`ctrl_reformat` (`3`):** adds a trailing newline + comment.
   - **`ctrl_docstring` (`3`):** inserts a docstring on a function without one.
   - **`ctrl_same_layer_import` (`3`):** adds one cycle-free import inside the **exact same layer** (`lu == lv`), which `AR2`/`AR6` must ignore!
   - **`gold_pr` (`8`):** unmodified SWE-bench gold PRs (`3` seaborn, `3` flask, `2` requests).

**Analogy:** A chef testing a smoke alarm (`prreview`) with 40 carefully controlled test dishes (some burnt, some harmlessly steaming) plus 8 real restaurant orders (`gold_pr`), discarding any test dish that accidentally sets off two alarms at once (`resample on oracle reject`).

### 2. The real code (`eval/make_injections.py`, lines 516–549 & 785–794)
```python
# Leaf preference + resampling until oracle accepts
517:     rng.shuffle(candidate_pool)
518:     candidate_pool.sort(
519:         key=lambda item: (round(len(nx.ancestors(g_base, item[0])) / max(1, g_base.number_of_nodes()), 2),)
520:     )
521:     for u, targets in candidate_pool:
...
538:             oracle = verify_mutation(...)
547:             if not oracle.valid:
548:                 continue                      # reject double regressions & try next candidate!
```
```python
# Assigning expected_min_verdict by construction
786:                     if kind == "AR3_coupling": exp_verdict = "comment"
788:                     elif kind == "AR1_cycle" and len(set(layers)) == 1 and edge is not None:
789:                         pkg_u, pkg_v = edge[0].rsplit(".", 1)[0], edge[1].rsplit(".", 1)[0]
791:                         exp_verdict = "comment" if pkg_u == pkg_v else "request_changes"
793:                     else: exp_verdict = "request_changes"
```
Notice how `expected_min_verdict` is derived purely from construction rules—never from running our scoring engine! Same-package `AR1` (init-level cycle → `medium` risk) and `AR3` (`medium`) expect `"comment"`, while cross-package `AR1`/`AR2`/`AR6`/`SEC` expect `"request_changes"` (note: `"block"` for `SEC_secret` satisfies `"request_changes"` as a *minimum* expected verdict!).

### 3. Try it
```bash
git show 0ff688d:eval/make_injections.py | sed -n '184,256p'
```
Expected output: shows the exact 5 circularity-control snippets and 3 secret templates built from concatenated substrings.

### 4. What would break if we removed it
1. Without oracle-driven resampling, ~half of randomly drawn `low -> top` structural pairs would create *both* a cycle and a layer violation, corrupting per-type `precision`/`recall`!
2. Without leaf-first sorting (`nx.ancestors`), injections into central Flask hubs would trigger `AR4` on almost every positive example.

### 5. Honest weaknesses
- Preferring low-blast-radius modules (`len(nx.ancestors)`) makes our injected regressions slightly cleaner than random real-world hub edits (a mild artificial realism bias, partially countered by keeping 8 unmodified SWE-bench `gold_pr`s!).
- Only `5` `SEC_sast` examples exist in the frozen 48-item set (so each miss moves `SEC_sast` recall by `20%`!).

### 6. Defense line
*"The generator prefers low-centrality targets to isolate each fault cleanly, resamples whenever `eval/oracle.py` flags ambiguity, embeds 40% `SEC_sast` circularity controls, and derives `expected_min_verdict` purely by construction."*

---

## 3. Reading the Frozen Manifest (`injection_manifest.json`) & Composition Table

### 1. Exact Composition of the 48-Example Benchmark (`seed=42`, Commit `0ff688d`)

| `kind` | Total | DEV | TEST | Notes / Construction Role |
|---|---:|---:|---:|---|
| `AR1_cycle` | **6** | 3 | 3 | 1 added import closing a cycle (no layer violation) |
| `AR2_layer_violation` | **5** | 3 | 2 | 1 upward layer edge (no cycle, not `AR6`) |
| `AR6_bypass` | **5** | 2 | 3 | 1 downward edge skipping `>=2` layers (no cycle) |
| `AR3_coupling` | **4** | 2 | 2 | `9` non-cyclic, same/allowed-layer imports from 1 module |
| `SEC_sast` | **5** | 3 | 2 | `3` rule-matched + **`2` circularity controls** (`1` DEV, `1` TEST) |
| `SEC_secret` | **3** | 1 | 2 | `2` AWS keys + `1` RSA private key |
| **Positives Subtotal** | **28** | **14** | **14** | Exact 14/14 positive balance |
| `ctrl_docstring` | **3** | 2 | 1 | Neutral control (zero graph change) |
| `ctrl_reformat` | **3** | 1 | 2 | Neutral control (trailing comment) |
| `ctrl_rename_var` | **3** | 2 | 1 | Neutral control (token-safe local variable rename) |
| `ctrl_same_layer_import` | **3** | 1 | 2 | Neutral control (valid same-layer import, no cycle) |
| `gold_pr` | **8** | 4 | 4 | Unmodified SWE-bench gold PRs (`3` seaborn, `3` flask, `2` requests) |
| **Negatives Subtotal** | **20** | **10** | **10** | Exact 10/10 negative balance |
| **TOTAL** | **48** | **24** | **24** | **Hosts:** `flask` 16, `requests` 11, `seaborn` 11, `toy` 10 |

### 2. Every Field of a `ManifestExample` (Real Entry from `0ff688d`)
Here is a real DEV entry directly from `git show 0ff688d:eval/datasets/injection_manifest.json`:
```json
{
  "id": "ar2_layer_violation_01_toy",
  "split": "dev",
  "kind": "AR2_layer_violation",
  "host_repo": "toy",
  "repo_dir": "data/repos/toy_host/repo",
  "arch_config": "eval/datasets/arch/toy.yaml",
  "base_sha": "7dff276fafb448c18caa4862dc07ccef33e91a6a",
  "head_sha": "cb5888e01f76cebfd287e009efe111f7fa0f52d5",
  "category": "AR2_layer_violation",
  "file": "src/myapp/services/inventory.py",
  "edge": ["myapp.services.inventory", "myapp.cli.runner"],
  "layers": ["application", "interface"],
  "k": null,
  "cwe": null,
  "template_id": null,
  "expected_min_verdict": "request_changes",
  "notes": ""
}
```
- **`id` & `split`:** unique ID + frozen `"dev"` or `"test"` partition (`_stratified_split` balances every kind and `SEC_sast_control` within `<= 1`).
- **`kind` vs `category`:** `kind` distinguishes the 4 neutral control mechanisms (`ctrl_*`) and `gold_pr`; `category` is the expected detector taxonomy string (`"AR2_layer_violation"` etc.) or `null` for all 20 negatives!
- **`host_repo`, `repo_dir`, `arch_config`, `base_sha`, `head_sha`:** exact inputs passed to `run_review()`.
- **`file`, `edge`, `layers`, `k`, `cwe`, `template_id`:** exact ground-truth target used by `eval/metrics.py` to judge true positives (`TP` requires matching `category`, `file`, and `edge`!).
- **`expected_min_verdict` & `notes`:** construction-derived verdict expectation (`comment`, `request_changes`, `approve_or_comment`) and `"circularity_control"` tag for non-matching SAST controls.

### 3. Try it (Read-Only Manifest Inspection)
```bash
git show 0ff688d:eval/datasets/injection_manifest.json | python3 -c "
import json, sys
from collections import Counter
m = json.load(sys.stdin)
ex = m['examples']
print('Total:', len(ex), 'Splits:', dict(Counter(e['split'] for e in ex)))
print('Hosts:', dict(Counter(e['host_repo'] for e in ex)))
print('Circularity controls:', [(e['id'], e['split'], e['template_id']) for e in ex if e['notes']=='circularity_control'])
"
```
Expected output: `Total: 48 Splits: {'test': 24, 'dev': 24}`, `Hosts: {'flask': 16, 'requests': 11, 'seaborn': 11, 'toy': 10}`, and the 2 circularity controls (`sec_sast_04_seaborn` in `test`, `sec_sast_05_flask` in `dev`).

### 4. Benchmark Generation Tests (`tests/test_benchmark_gen.py`)
Four automated tests guard this whole pipeline:
1. **`test_import_independence_guard`:** AST-checks `eval/oracle.py` and `eval/make_injections.py` have zero imports from `prreview.agents`/`graph`/`synthesis`/`llm_steps`.
2. **`test_oracle_accepts_valid_and_rejects_double_regressions`:** proves pure `AR2` passes, double `AR1+AR2` fails, and broken syntax fails.
3. **`test_manifest_schema_stratification_and_determinism`:** verifies 48 examples, 24/24 split, `<=1` balance per stratum, `>=30%` circularity controls (`1` DEV / `1` TEST), no raw AWS literal in `make_injections.py`, and byte-identical JSON regeneration (`rebuild=False`).
4. **`test_rebuild_recreates_identical_shas_on_3_examples`:** rebuilds `toy_host` cleanly into `tmp_path` and checks all 3 commit SHAs match `injection_manifest.json` bit-for-bit!

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose a repo has **4 layers** (index `0` top → `3` bottom):
`0: interface (api)`, `1: application (svc)`, `2: domain (core)`, `3: infrastructure (db, log)`.
And existing edges in `base` are: `api -> svc`, `svc -> core`, `core -> db`, `db -> log`.

For each proposed **single added import edge**, decide what `eval/oracle.py`'s `verify_mutation` does: **Accept as `AR1_cycle`**, **Accept as `AR2_layer_violation`**, **Accept as `AR6_bypass`**, **Accept as `ctrl_same_layer_import`**, or **Reject (explain why)**!

1. Add `log -> api` (`infrastructure` → `interface`), asked as `AR2_layer_violation`.
2. Add `api -> core` (`interface` → `domain`), asked as `AR6_bypass`.
3. Add `log -> db` (`infrastructure` → `infrastructure`), asked as `AR1_cycle`.
4. Add `core -> svc` (`domain` → `application`), asked as `AR2_layer_violation`.

---

## Check Questions (Answers at the bottom)

1. Why does `_pick_and_verify_structural()` sort candidates by **lowest blast-radius ratio** (`len(nx.ancestors)`) before picking an injection site, and what mild benchmark bias does that introduce?
2. Why does `make_injections.py` use `git commit-tree` + temporary `GIT_INDEX_FILE` + `2026-12-01T12:00:00Z` instead of `git checkout` + `git commit`?
3. Look at `ar1_cycle_01_toy` in Section 3 (`myapp.services.orders -> myapp.services.notifications`): why is `expected_min_verdict` set to `"comment"` there, while `ar2_layer_violation_01_toy` expects `"request_changes"`?

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. **REJECTED (`AR2_layer_violation`):** Because `api -> svc -> core -> db -> log` already exists in `base`, adding `log -> api` creates **both** an upward layer violation (`3 -> 0`) **and** a 5-module cycle (`new_cycles` is non-empty)! The oracle rejects double regressions (`line 413`).
2. **ACCEPTED as `AR6_bypass`:** Layer indices are `0 -> 2` (`lv - lu = 2 >= 2`), downward (no `AR2`), and `core` cannot reach `api` (`0` new cycles).
3. **ACCEPTED as `AR1_cycle`:** `db` and `log` are both in layer `3` (`infrastructure`, so `is_ar2=False`, `is_ar6=False`), `db -> log` already exists in `base`, and `log -> db` closes a clean 2-module cycle!
4. **REJECTED (`AR2_layer_violation`):** Although `core -> svc` moves upward (`2 -> 1`), `svc -> core` already exists in `base`, so `core -> svc` ALSO creates a cycle (`svc <-> core`)! Again, rejected as a double regression.

### Check Question Answers
1. Sorting by `len(nx.ancestors)` avoids central hub modules so injected `AR1`/`AR2`/`AR3` examples don't simultaneously set off noisy `AR4_blast_radius` alerts. The honest trade-off is that our synthetic injections skew toward peripheral modules compared to organic PRs that modify central files (mitigated by including 8 unmodified SWE-bench `gold_pr`s).
2. Using Git plumbing (`hash-object`, temporary `GIT_INDEX_FILE`, `write-tree`, `commit-tree`, `update-ref`) with fixed author/committer timestamps guarantees byte-identical SHAs across `--rebuild` runs without disturbing any checked-out working tree.
3. Because `myapp.services.orders` and `myapp.services.notifications` share the same parent package (`myapp.services`) and same `"application"` layer (`pkg_u == pkg_v`), making it a package-init cycle (`medium` severity → `"comment"`). In contrast, `AR2_layer_violation` emits `high` severity, which maps by construction to `"request_changes"`.

</details>

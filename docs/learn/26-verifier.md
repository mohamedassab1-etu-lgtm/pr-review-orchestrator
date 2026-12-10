# Part 26 — The Deterministic Verifier (Ch. 2 Reflection), Sandbox Envelope, and Prompt Case Study

In Phase 4 (`752b6d0`), the `verify` node was a pass-through placeholder. In **Phase 5a** (commit `0ff688d`), we implemented the real **Verifier**: a second, **independent** deterministic check inside the sandbox that re-verifies the top findings using different tools (`ast`, single-rule `semgrep`, `radon`) before `synthesize` scores them.

> **Scope note (`0ff688d`):** Every line reference and recorded number here comes from commit `0ff688d` (before Phase 6 changes).

---

## 1. Reflection from Zero (Course Ch. 2) — Why a Deterministic Verifier, Not an LLM Critic?

### 1. In plain words + analogy
In **Course Chapter 2 (Reflection)**, an agent reviews its initial output before finalizing it. There are two very different ways to reflect:
1. **Self-critique (weak):** Ask the same LLM *"Are you sure your answer is right?"* Without new evidence, models frequently rubber-stamp their own mistakes.
2. **External-feedback reflection (strong, generator/critic split):** Hand the generator's output to a **critic with independent external evidence** (a compiler, unit test, or separate parser).

Here is the crucial design choice in Phase 5a: **our Verifier critic is NOT an LLM.** Why?
- **True tool independence:** Checking `tree-sitter`'s import edge with Python's built-in `ast` module, or `lizard`'s complexity with `radon`, tests the finding with a completely different parser.
- **Determinism & CPU budget:** Running `qwen2.5-coder:7b` on CPU adds ~30–70 seconds per call; our Docker `verify` test runs all candidate checks in one container call in **`14.3s`** total (and `0s` when nothing is verifiable).
- **Zero new prompt-injection surface:** A hostile comment inside `head_dir` can never trick the critic into dropping a genuine vulnerability! (An optional LLM critic remains future work.)

**Analogy:** Double-checking an architect's blueprint measurement with a laser tape measure (`ast` / `radon`) rather than asking the same drafter *"Does your sketch look right?"*

### 2. Why THIS project needs it & Docs vs Code Difference
- **Invariant 1 & Ablation `A1`:** Ensures top findings carry multi-tool confirmation (`Evidence(tool="verifier", kind="recheck")`), and lets Phase 5 measure the exact effect of verification by comparing `verify=True` (default) vs **Ablation `A1` (`verify=False`)**.
- **Code vs `docs/PROJECT_SPEC.md`:** Watch out for two stale lines left over in `PROJECT_SPEC.md`: §11 (lines `318`, `323`) and §13 (line `336`) still mention `"Verifier (skeptical critic)"` and `"Verifier... stay on the host"`, whereas updated **§12 (lines `325–332`)** and the real `0ff688d` code run a **code-owned deterministic Verifier inside the Docker sandbox** (`run_verify_sandboxed`), with zero LLM calls and a single pass (`loops` stays `0`).

### 3. The 60-Second Defense Answer: *"Why a deterministic verifier instead of an LLM critic?"*
> *"Professor, Course Chapter 2 shows that reflection only improves accuracy when the critic brings **external evidence** rather than asking an LLM to critique itself. In Phase 5a, our Verifier re-checks the top 5 findings in one offline container using completely independent tools: stdlib `ast` against `tree-sitter` for `AR1`/`AR2`/`AR6`, single-rule single-file `semgrep` for `SEC_sast`, and `radon` against `lizard` for `DEBT_complexity`.*
>
> *Python code—not a model—enforces the keep/downgrade/drop policy. This eliminates extra CPU inference latency (~30–70s per call on our 7B model), keeps verification 100% deterministic for Ablation A1, and avoids opening a new prompt-injection vector where hostile comments could talk an LLM critic into dropping real bugs."*

---

## 2. Independent Implementations & Verifiable vs Non-Verifiable Categories

### 1. In plain words + analogy
In `src/prreview/verifier.py`, `verify_findings_pure()` (`lines 616–655`) routes each finding by category:

| Finding Category | Original Analyser Tool | Independent Verifier Tool | Exact Check Rule | Possible Statuses |
|---|---|---|---|---|
| `AR1_cycle`, `AR2_layer_violation`, `AR6_bypass` | `tree-sitter` + `resolve.py` | Python **stdlib `ast`** + `_ast_index_modules` / `_resolve_ast_import` | Import at `start_line ± 2` must resolve to cited target in `head`, AND target must be **absent** in `base` (via rename lookup) | `confirmed`, `contradicted`, `inconclusive` |
| `SEC_sast` | Multi-rule `semgrep` batch | **Isolated single-rule, single-file `semgrep`** (`_recheck_sec_sast`) | Extracts only that `rule_id` into `/tmp/single_rule.yaml`, scans only that 1 file, checks `abs(line - cited_line) <= 2` | `confirmed`, `contradicted`, `inconclusive` |
| `DEBT_complexity` | `lizard` | **`radon.complexity.cc_visit`** (`_recheck_debt_complexity`) | Matches `Class::method` or leaf name within `±3` lines; confirms if `radon_cc >= 0.70 * cited_ccn` AND `radon_cc >= max(p90, 10.0)` | `confirmed`, **`inconclusive`** *(never contradicted!)* |
| `SEC_secret`, `DEBT_untested`, `AR3_coupling`, `AR4_blast_radius` | regex/entropy, file delta, graph metrics | **None** | Skipped—**NOT** in `VERIFIABLE_CATEGORIES` | `not_applicable` |

Look closely at **three critical rules**:
1. **Why `radon` can NEVER emit `"contradicted"` (`lines 601–613`):** `lizard` and `radon` use slightly different AST counting rules (e.g., for comprehensions or nested lambdas). A lower `radon` score means disagreement (`inconclusive` → downgrade 1 tier), not proof that complexity wasn't high.
2. **Why `SEC_secret` is `not_applicable`:** Never sending secret locations through another subprocess/file-reader prevents any tool log or `VerifyCheckItem.detail` from accidentally printing secret text!
3. **Consequence for `AR4` noise:** Because `AR4_blast_radius`, `AR3_coupling`, `SEC_secret`, and `DEBT_untested` are `not_applicable`, **the Verifier never touches or removes `AR4` false positives!**

**Analogy:** Checking three different claims at customs: checking a passport (`AR` import) with a UV scanner (`ast`), re-testing one suspect vial (`SEC_sast`) with a dedicated test strip (single-rule `semgrep`), and weighing luggage on a second scale (`radon` with 70% tolerance)—while sealed diplomatic pouches (`SEC_secret`) and airport crowd counts (`AR4`) pass straight through as `not_applicable`.

### 2. The real code (`src/prreview/verifier.py`, lines 363–411, 598–613)
```python
# src/prreview/verifier.py — AR edge check
363:     cited_line = finding.location.start_line or 1
365:     near_targets: set[str] = set()
366:     for imp in head_imports:
367:         if abs(imp.line - cited_line) <= LINE_MATCH_TOLERANCE:          # +/- 2 lines
368:             near_targets.update(_resolve_ast_import(head_src_mod, imp, h_mod_to_rel, h_pkgs))
370:     matching_targets = {v for _u, v in cited_edges if v in near_targets}
371:     if not matching_targets:
372:         return VerifyCheckItem(finding_id=finding.id, status="contradicted", tool="ast", ...)
...
398:         if matching_targets & base_targets:                             # already existed in base!
399:             return VerifyCheckItem(finding_id=finding.id, status="contradicted", tool="ast", ...)
406:     return VerifyCheckItem(finding_id=finding.id, status="confirmed", tool="ast", ...)
```
```python
# src/prreview/verifier.py — Debt complexity check (never contradicted!)
598:     radon_cc = float(matched_block.complexity)
599:     floor = max(float(ev_data.get("p90") or ABS_COMPLEXITY_FLOOR), ABS_COMPLEXITY_FLOOR)
600:     ratio_thresh = RADON_COMPLEXITY_RATIO * float(cited_ccn)            # 0.70 * lizard CCN
601:     if radon_cc >= ratio_thresh and radon_cc >= floor:
602:         return VerifyCheckItem(finding_id=finding.id, status="confirmed", tool="radon", ...)
608:     return VerifyCheckItem(finding_id=finding.id, status="inconclusive", tool="radon", ...)
```

### 3. Try it
```bash
git show 0ff688d:src/prreview/verifier.py | sed -n '30,48p;578,614p'
```
Expected output: prints `VERIFIABLE_CATEGORIES` and the exact `radon` `70%` / `ABS_COMPLEXITY_FLOOR = 10.0` comparison returning only `"confirmed"` or `"inconclusive"`.

### 4. What would break if we removed `radon`'s no-contradiction rule
If `radon_cc < 0.70 * lizard_ccn` dropped findings as `"contradicted"`, legitimate complex Python comprehensions counted differently by `radon` vs `lizard` would be wiped out silently instead of just downgraded one tier.

### 5. Honest weaknesses (Common-Mode Failure & Scope!)
- **Common-mode failure:** Although `ast` parses differently from `tree-sitter`, *we wrote both module resolvers* (`resolve.py` and `_resolve_ast_import` in `verifier.py`). If both share the exact same blind spot on complex Python package imports (such as relative/dynamic paths in `pallets/flask`), **both tools will agree on the wrong answer!**
- **Existence != Importance:** Re-checking confirms an import edge or Semgrep match *exists* on disk—not whether the architectural warning is practically important.

### 6. Defense line
*"Each verifiable category is cross-checked by an independent parser or isolated single-rule run (`ast` vs `tree-sitter`, single-rule vs batch `Semgrep`, `radon` vs `lizard`), with `radon` intentionally restricted to `confirmed`/`inconclusive` because counting definitions differ across tools."*

---

## 3. Code-Owned Policy Table, `verify_node`, and Recorded Docker Results

### 1. In plain words + analogy
Once the sandbox returns `VerifyReport`, **`verify_node`** and **`apply_verify_policy`** (`src/prreview/nodes/verify.py`, lines 46–184) execute a strictly code-owned workflow:
1. **Candidate cap (`select_verify_candidates`):** picks at most the **top 5** (`MAX_VERIFY_FINDINGS = 5`) highest-risk findings among `VERIFIABLE_CATEGORIES`.
2. **One container call:** sends all ≤5 findings together in **one** `run_verify_sandboxed(...)` call (zero container launches if `candidates` is empty or `verify=False` = Ablation `A1`).
3. **Policy owned by code (`apply_verify_policy`):**

| Verifier `status` | Action on Finding | Evidence Added | Notice Added? |
|---|---|---|---|
| `confirmed` | **Kept unchanged** | `Evidence(tool="verifier", kind="recheck", data={status, tool, previous_severity, detail})` | Summary count (`N confirmed...`) |
| `inconclusive` | **Downgraded 1 severity level** (`critical->high->medium->low->info`) | Same `Evidence`, with original severity saved in `previous_severity` | Summary count (`...M downgraded...`) |
| `contradicted` | **Dropped completely** | *(Finding removed)* | `"Verifier dropped K finding(s): <ids>"` |
| `not_applicable` *(or unchecked past top 5)* | **Unchanged** | None | None |

4. **Fail-safe on sandbox failure (`lines 155–165`):** if Docker is unavailable (`DockerUnavailable`), times out, or raises `SandboxError`, `verify_node` catches it, leaves **`all_findings` 100% unchanged**, and appends `"Verifier unavailable (...); findings left unchanged."` Never drops findings silently, never runs unsandboxed silently!

**Recorded Real Docker Results (`0ff688d`, `14.3s` test):**
- **`regress/ar1-cycle`:** `confirmed` by tool `ast` (`"AST confirmed new edge target(s): myapp.services.notifications"`).
- **`regress/sec-sql-injection`:** `confirmed` by tool `semgrep` (`"Single-rule Semgrep confirmed py-sql-injection at line 10"`).
- **13 toy branches (`verify=True` vs `verify=False`):** all 13 verdicts and impact scores are **identical** (`verified_dropped == 0.0`).

### 2. The real code (`src/prreview/nodes/verify.py`, lines 62–109, 153–175)
```python
 74:         check = checks_by_id.get(f.id)
 75:         if check is None or check.status == "not_applicable":
 76:             verified.append(f.model_copy(deep=True))
 77:             continue
 79:         prev_sev = f.severity
 80:         ev = Evidence(tool="verifier", kind="recheck", data={"status": check.status, "tool": check.tool, "previous_severity": prev_sev, "detail": check.detail})
 90:         if check.status == "contradicted":
 91:             dropped_ids.append(f.id)
 92:             continue
 94:         new_sev = _SEVERITY_DOWNGRADE[prev_sev] if check.status == "inconclusive" else prev_sev
```

### 3. Try it
```bash
git show 0ff688d:tests/test_verifier.py | sed -n '258,292p'
```
*(Or inside your activated virtualenv on your laptop: `pytest -q tests/test_verifier.py::test_non_verifiable_and_apply_policy_table`.)*
Expected output: verifies `not_applicable` (`SEC_secret`, `AR3`, `AR4`, `DEBT_untested`) stay untouched, `confirmed` stays `high` with verifier evidence, `inconclusive` drops `high -> medium` keeping `previous_severity="high"`, and `contradicted` is dropped and listed in `dropped_ids`.

### 4. What would break if we removed it
Without fail-safe error handling (`lines 155–165`), a transient Docker timeout during verification would crash the entire `prreview review` run even after all 3 analysts already succeeded!

### 5. Honest weaknesses
- Checking only `MAX_VERIFY_FINDINGS = 5` means on a massive PR with 12 verifiable findings, findings #6–#12 remain unverified (`check is None`, unchanged).

### 6. Defense line
*"`verify_node` packs the top 5 verifiable findings into one fail-safe sandbox call, keeps confirmed alerts, downgrades inconclusive ones by one severity tier, drops contradicted ones with explicit notices, and changes nothing if Docker fails."*

---

## 4. Hardened Sandbox Payload Envelope (`SandboxEnvelope` + Double Path Validation)

### 1. In plain words + analogy
Previously (`Phases 1.5–4`), containers only read `PRContext` on `STDIN` and wrote `AgentReport` (`Literal["dependency", "debt", "security"]`) on `STDOUT`. Because the Verifier needs to know **which findings to re-check**, Phase 5a extended the protocol cleanly:
- **Host wraps `SandboxEnvelope(pr=pr_in, payload={"findings": [...]})`** (`extra="forbid"`, `src/prreview/verifier.py`, lines 118–125).
- **`VerifyReport` is its own Pydantic model (`lines 94–100`)** instead of abusing `AgentReport` (preserving `AgentReport`'s closed `Literal` contract).
- **Double bounds & path validation (`test_malicious_verify_payload_rejected_host_and_container`):**
  - Size cap: **`MAX_VERIFY_PAYLOAD_BYTES = 1 MB`** checked on host (`sandbox.py`, line 488) AND **`MAX_STDIN_BYTES = 2 MB`** checked inside container (`sandbox_entry.py`, line 174).
  - Path check: any `location.path` containing `..`, starting with `/` or `-`, or escaping `head_dir` via symlink is rejected **on the host** (`VerifyPayload._validate_finding_paths`, line 112 → `SandboxError`) **AND again inside the container** (`_run_verify_handler` + `safe_resolve_in_worktree` → exit code `2`)!

**Analogy:** Dual X-ray baggage screening: the airline checks your suitcase weight and banned items before loading (`host`), and customs checks the sealed crate again upon opening (`container`).

### 2. The real code (`src/prreview/sandbox_entry.py`, lines 151–167 & 188–196)
```python
151: def _run_verify_handler(pr: PRContext, payload: dict[str, object] | None, config_arg: Path | None) -> VerifyReport:
157:     if payload is None:
158:         raise ValueError("Missing payload for sandbox 'verify' entrypoint")
159:     validated = VerifyPayload.model_validate(payload)          # enforces max_length=5 & _validate_safe_rel_path
160:     head_dir = Path(pr.head_dir)
161:     for finding in validated.findings:
163:         safe_resolve_in_worktree(head_dir, finding.location.path)  # containment + symlink check
166:     return verify_findings_pure(pr, validated.findings, config_path=config_arg)
```

### 3. Try it
```bash
git show 0ff688d:tests/test_verifier.py | sed -n '294,327p'
```
*(Or in your virtualenv: `pytest -q tests/test_verifier.py::test_malicious_verify_payload_rejected_host_and_container`.)*
Expected output: confirms `../etc/passwd`, `--config=evil.py`, `/etc/passwd`, and `>1 MB` payloads fail cleanly on both host and container sides.

### 4. What would break if we removed it
Trusting unvalidated `finding.location.path` strings inside the container would let a tampered finding smuggle `--config=evil.py` as a Semgrep CLI option or inspect `/etc/passwd` outside `/work/head`.

### 5. Honest weaknesses
- `SandboxEnvelope.payload` uses `dict[str, Any] | None` as the outer container field for extensibility, relying on `_run_verify_handler` (`VerifyPayload.model_validate`) to tighten types immediately upon entry.

### 6. Defense line
*"The Verifier passes findings through `SandboxEnvelope` using its own strict `VerifyReport` schema, capping payload/stdin at 1 MB/2 MB and validating path safety identically on both host and container sides."*

---

## 5. Phase 5a Fixes & Synthesizer Diagnosis Case Study

### 1. Two small polish fixes (`0ff688d`)
1. **Triage downgrade notices (`enrich.py`, lines 79–87):** whenever `triage_security_findings` downgrades a `SEC_sast` finding to `"info"`, `enrich` appends `"LLM triage downgraded N finding(s): <id> (was <severity>)"` (and `previous_severity` stays stored inside `Evidence`), making invisible triage changes easy to spot in `report.md`.
2. **Accurate template phrasing (`synthesizer.py`, lines 138–145):** `template_summary()` now says `"Address high-severity items listed below before merging."` **only** when at least one `critical` or `high` finding exists—otherwise it says `"Review the items listed below before merging."`

### 2. Case Study: Diagnosing Why Phase 4's Synthesizer Used the Template
Remember from Part 24: on our Phase 4 cold `qwen2.5-coder:7b` run of `regress/sec-sql-injection`, **`llm_calls` was `3`** (1 triage + 2 synthesizer attempts) and the summary came out as the deterministic template!

**How Phase 5a diagnosed it (`graph.py`, lines 126–127 & 244–245):**
1. We preserved the exact rejection reason from `synthesize_summary_with_reason()` into both **`FinalReview.notices`** (`"summary: template (LLM output rejected: sentence_count_guard)"`) and `trace.jsonl` (`trace_error`).
2. Inspecting the real 7B outputs revealed: **both LLM attempts produced valid JSON with real, grounded finding IDs**—only failing our `"summary must contain 3 to 5 sentences"` rule because `qwen2.5-coder:7b` naturally wrote **1 or 2 sentences**!
3. **The Golden Rule — Fix the PROMPT, NEVER Loosen the Guard:**
   Instead of weakening our `MIN_SUMMARY_SENTENCES = 3` guard to make the metric look prettier, we updated `SYNTHESIZER_SYSTEM` (`synthesizer.py`, lines 39–42) with an explicit three-sentence blueprint:
   ```text
   - 'summary' MUST contain 3 to 5 distinct complete sentences ending with periods:
     Sentence 1: state verdict_read_only, impact_score_read_only/100, and total_findings.
     Sentence 2: describe the highest-priority finding using its exact id and path.
     Sentence 3: summarize remaining findings or analyst status and remediation focus.
   ```
4. **Re-test result:** Attempt 1 passed immediately! Total **`llm_calls = 2`** (`1` triage + `1` synthesizer), outputting a grounded 3-sentence summary citing the real finding ID!

---

## Do-It-By-Hand Exercise (Answers at the bottom)

Suppose a PR has **6 findings** (`MAX_VERIFY_FINDINGS = 5`), ordered by risk descending as shown below, and `verify_node` receives the given verifier statuses:

| Rank | Finding ID | Category | Initial Severity | Verifier Status |
|---|---|---|---|---|
| #1 | `SEC_secret:a1` | `SEC_secret` | `critical` | *(not verifiable)* |
| #2 | `AR2_layer_violation:b2` | `AR2_layer_violation` | `high` | `confirmed` |
| #3 | `SEC_sast:c3` | `SEC_sast` | `high` | `contradicted` |
| #4 | `AR1_cycle:d4` | `AR1_cycle` | `medium` | `inconclusive` |
| #5 | `DEBT_complexity:e5` | `DEBT_complexity` | `medium` | `confirmed` |
| #6 | `DEBT_complexity:f6` | `DEBT_complexity` | `low` | `inconclusive` |
| #7 | `AR6_bypass:g7` | `AR6_bypass` | `low` | *(outside top 5!)* |

1. Which **5** findings actually get sent to the sandbox Verifier (`select_verify_candidates`)? *(Careful: check Rank #1!)*
2. For each of the 7 findings, give its **final status (kept/dropped)** and **final severity**.
3. What values appear in `FinalReview.cost` for `verified_confirmed`, `verified_downgraded`, `verified_dropped`, and what notices does `verify_node` add?

---

## Check Questions (Answers at the bottom)

1. Why is our Phase 5a Verifier deterministic code inside the sandbox (`ast`, single-rule `semgrep`, `radon`) rather than an LLM critic on the host, and what common-mode weakness still remains between `resolve.py` and `verifier.py`?
2. Why can `DEBT_complexity` (`radon`) return `confirmed` or `inconclusive`, but **never** `contradicted`, and why does the Verifier leave `AR4_blast_radius` noise completely untouched?
3. When we diagnosed why `qwen2.5-coder:7b` triggered `template_summary()` twice in Phase 4 (`sentence_count_guard`), why was changing `SYNTHESIZER_SYSTEM` the right scientific fix instead of lowering `MIN_SUMMARY_SENTENCES` to `1`?

---

<details>
<summary>Answers to Exercise & Check Questions (try before opening!)</summary>

### Do-It-By-Hand Answers
1. **`SEC_secret:a1` is NOT in `VERIFIABLE_CATEGORIES`!** So `select_verify_candidates` skips #1 and sends the top 5 *verifiable* findings: **`b2`, `c3`, `d4`, `e5`, `f6`** (`g7` is #6 among verifiable findings and is not checked).
2. Final list (6 surviving findings):
   - **`a1`** (`SEC_secret`): kept at **`critical`** (`not_applicable`, unchanged, no verifier evidence).
   - **`b2`** (`AR2_layer_violation`): kept at **`high`** (`confirmed`, verifier evidence added).
   - **`c3`** (`SEC_sast`): **DROPPED** (`contradicted`).
   - **`d4`** (`AR1_cycle`): kept, **downgraded `medium -> low`** (`inconclusive`, `previous_severity="medium"`).
   - **`e5`** (`DEBT_complexity`): kept at **`medium`** (`confirmed`, verifier evidence added).
   - **`f6`** (`DEBT_complexity`): kept, **downgraded `low -> info`** (`inconclusive`, `previous_severity="low"`).
   - **`g7`** (`AR6_bypass`): kept at **`low`** (outside top-5 cap, unchecked).
3. `verified_confirmed = 2.0` (`b2`, `e5`), `verified_downgraded = 2.0` (`d4`, `f6`), `verified_dropped = 1.0` (`c3`). Notices added: `"Verifier dropped 1 finding(s): SEC_sast:c3"` and `"Verifier checked 5 finding(s): 2 confirmed, 2 downgraded, 1 dropped."`

### Check Question Answers
1. Running `ast`, single-rule `semgrep`, and `radon` inside the sandbox provides true cross-tool external evidence (Ch. 2), costs zero LLM tokens/latency, stays deterministic for Ablation `A1`, and creates zero new prompt-injection surface. Its main limitation is **common-mode failure**: both `resolve.py` and `verifier.py`'s `_resolve_ast_import` were written by us, so any shared bug in Python import resolution fools both.
2. `lizard` and `radon` count cyclomatic complexity branches slightly differently, so a lower `radon` count indicates uncertainty (`inconclusive` → downgrade 1 tier), never proof of absence. Meanwhile, `AR4_blast_radius` (along with `AR3`, `SEC_secret`, and `DEBT_untested`) is `not_applicable` (`not in VERIFIABLE_CATEGORIES`), so the Verifier passes `AR4` findings straight through untouched.
3. Because the 7B model wasn't hallucinating—it just needed explicit 3-sentence formatting guidance (`Sentence 1 / 2 / 3`). Adjusting the prompt solved the root formatting behavior (`llm_calls=2`, attempt 1 passed) without weakening our output contract (`MIN_SUMMARY_SENTENCES = 3`) after seeing test failures.

</details>

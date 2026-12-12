# Part 43 — Reproducibility and Delivery: Rescoring, the Lock File, `reproduce.sh`, README, DEMO.md, and Your Phase 7 Defense

**Estimated reading time:** 30 minutes
**Phase:** 7c (demo kit and delivery), commit `3ca1023`
**Files:** [`eval/export_runs.py`](../../eval/export_runs.py), [`eval/rescore.py`](../../eval/rescore.py),
[`eval/results/runs/`](../../eval/results/runs/) (10 compact files, 204 KB), [`tests/test_rescore.py`](../../tests/test_rescore.py),
[`requirements.lock`](../../requirements.lock), [`scripts/reproduce.sh`](../../scripts/reproduce.sh),
[`scripts/check.sh`](../../scripts/check.sh), [`README.md`](../../README.md), [`docs/DEMO.md`](../../docs/DEMO.md)

The last question a professor asks about any results table is: *"How do I know these numbers are real, and could I get them myself?"*
Phase 7c answers it at three levels of cost, then packages everything for delivery: README, demo script, and this defense.

---

## 1. Three levels of reproducibility

### In plain words
- **Reproducible** means another person, with your materials, gets the same result.
- There are degrees. Recomputing a table from saved results is cheap; re-running every experiment from raw data is expensive. A good
  project offers both and says honestly which is which.

**Analogy.** Checking a restaurant bill. Level 1: re-add the lines on the receipt (seconds). Level 2: check the kitchen still has the
same equipment and can cook one dish (an install check). Level 3: cook the whole meal again from raw ingredients (an hour, and you
need to buy the ingredients).

```text
Level   Command                              Cost                      What it proves
-----   -----------------------------------  ------------------------  ---------------------------------------------
1       python eval/rescore.py --final       ~9 s, no model, no Docker  the committed results -> the committed table
2       scripts/reproduce.sh                 minutes, needs network     a fresh clone installs and runs a review
3       download datasets + run_benchmark    ~1 hour + downloads        detectors -> results, from scratch (DEV only:
                                                                        TEST is single-use by design, Part 34)
```

Course link, **Ch.1 (evals and traces)**: an evaluation you cannot re-check is an anecdote. Level 1 makes every number of the
results table checkable by anyone with the repository.

---

## 2. Compact run files: what is kept, what is dropped

### In plain words
The raw outputs of the evaluation runs live in `reports/eval/<run_id>/` (4.3 MB here): full `final.json` reports with explanations,
code snippets, traces, Markdown. That folder is **git-ignored** (rule 03: no generated reports in git), so a clone of the repository
does not have it, and the table could not be recomputed from git alone.

`eval/export_runs.py` writes a **compact** copy of each of the 10 committed runs (5 configs x DEV/TEST) to
`eval/results/runs/<run_id>.jsonl`, keeping **only what the metrics read**.

### The real code
`export_runs.py` lines 40-71:

```python
41  _EVIDENCE_KEYS = frozenset({"edge", "edges", "added_edges", "members", "status", "rule_id", "cwe", "verdict"})

53  def compact_evidence(ev: dict[str, Any]) -> dict[str, Any]:
55      raw = ev.get("data")
57      kept = {k: data[k] for k in sorted(data) if k in _EVIDENCE_KEYS}
58      return {"tool": ev.get("tool"), "kind": ev.get("kind"), "data": kept}

61  def compact_finding(f: dict[str, Any]) -> dict[str, Any]:
64      return {
65          "id": f.get("id"), "category": f.get("category"), "severity": f.get("severity"),
68          "introduced_by_pr": f.get("introduced_by_pr", True),
69          "location": {k: loc.get(k) for k in ("path", "start_line", "end_line")},
70          "evidence": [compact_evidence(ev) for ev in f.get("evidence") or [] if isinstance(ev, dict)],
71      }
```

- **41**: an **allow-list** of evidence keys: the edges the oracle matches (Part 27), cluster members, verifier status, Semgrep rule id,
  CWE, triage verdict. Everything else is dropped.
- **Dropped on purpose**: titles, explanations, suggestions, code snippets. Two reasons: size (204 KB instead of 4.3 MB), and safety (a
  snippet is text from a third-party repository; it does not belong in our committed results).
- One line per example, `sort_keys=True` (line 98), so the files are stable and diff cleanly.

A real line (shortened):
```json
{"config": "b3_full", "error": null, "example_id": "ar1_cycle_01_toy",
 "final": {"cost": {"llm_calls": 0.0, "seconds": 3.1375, ...},
           "findings": [{"category": "AR1_cycle",
                         "evidence": [{"data": {"added_edges": [["myapp.services.orders", "myapp.services.notifications"]]},
                                       "kind": "cycle", "tool": "networkx"},
                                      {"data": {"status": "confirmed"}, "kind": "recheck", "tool": "verifier"}], ...
```

The test `test_compact_finding_drops_snippets_and_prose` (`tests/test_rescore.py` lines 47-63) feeds a finding with a title, an
explanation and a `snippet` in its evidence, and checks they are all gone while `rule_id` stays.

---

## 3. `eval/rescore.py`: recompute the table, prove it is identical

### In plain words
Rescoring takes the compact files, puts them where the **frozen** report code expects raw runs, runs that code, and compares every
headline number with the committed `eval/results/*.json`. It writes nothing in the repository.

### The real code
`rescore.py` lines 44-79:

```python
44  def stage_runs(runs_dir: Path, staging: Path) -> list[str]:
47      for path in sorted(runs_dir.glob("*.jsonl")):
48          target = staging / path.stem
49          target.mkdir(parents=True, exist_ok=True)
50          shutil.copyfile(path, target / "results.jsonl")      # same layout as reports/eval/<run_id>/

55  def rescore(runs_dir=DEFAULT_RUNS_DIR, *, manifest_path=DEFAULT_MANIFEST, final=True, quiet=False):
63      with tempfile.TemporaryDirectory(prefix="prreview-rescore-") as tmp:
64          staging = Path(tmp) / "reports"
65          out_dir = Path(tmp) / "results"                      # output in /tmp, never eval/results
66          available = stage_runs(runs_dir, staging)
67          if final:
68              run_ids = resolve_final_test_runs(staging)       # b1, a1, a2, b3, b0 on TEST
            ...
73              return generate_reports(run_ids, manifest_path=manifest_path, reports_root=staging,
                                        results_dir=out_dir, final_mode=final)
```

- **The staging trick (44-50)**: the compact files are copied into a temporary folder with exactly the layout of the raw runs
  (`<run_id>/results.jsonl`). The **frozen** `eval/report.generate_reports` (Phase 5-6, the code that produced the committed results)
  then runs unchanged. Rescoring adds no new metric code that could disagree with the original.
- **65**: the output goes to the temporary folder; the committed `eval/results/` is never overwritten. And nothing here touches the
  TEST ledger `eval/datasets/test_runs.jsonl` (rescoring is not a TEST run: no review runs at all).
- `compare_with_committed` (lines 93-102) prints one line per run and number, `same` or `DIFF`, and `main` returns exit code 1 on any
  `DIFF`.

**Why exact equality is possible.** Every number, including the 95 % bootstrap intervals, is a deterministic function of the inputs:
the bootstrap uses `random.Random(seed)` with `seed=42` (`eval/metrics.py` lines 405-411). Same code + same inputs + same seed = the
same numbers, to the last digit.

The test, `test_rescore_final_reproduces_committed_test_numbers_exactly` (lines 28-44), goes further than the headline: it asserts
`summary == committed` for each of the 5 TEST runs (the **entire** summary: intervals, per-type table, cost), `result["paired"] ==
final_summary["paired"]` (the paired comparisons), and `micro.f1 == 0.9655` for B3. It runs in the normal `pytest -q`.

### Try it
This is the one command the README gives to reproduce the main table (about 9 s and 50 MB here; writes only to a temporary folder):
```bash
source ~/.venvs/prreview/bin/activate && python eval/rescore.py --final 2>&1 | tail -8
```
Expected (last lines):
```text
same b0_diff_llm_test     micro.f1           rescored=0.2286 committed=0.2286
same b0_diff_llm_test     macro.f1           rescored=0.2778 committed=0.2778
same b0_diff_llm_test     fp_per_negative    rescored=0.8 committed=0.8
same b0_diff_llm_test     verdict_accuracy   rescored=0.7917 committed=0.7917
same b0_diff_llm_test     impact_score_auc   rescored=0.6964 committed=0.6964

25 of 25 headline numbers identical.
```
(5 configurations x 5 numbers. Above them you would see B3: micro F1 0.9655, macro F1 1.0, FP/neg 0.1, verdict accuracy 1.0, AUC 0.9929.)
Check afterwards that nothing changed: `git status --short eval/` prints nothing.

The test, one command:
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_rescore.py::test_rescore_final_reproduces_committed_test_numbers_exactly
```
Expected: `1 passed`.

### What would break without it
A clone of the repository would contain the results table but not the data behind it. The only way to check a number would be to re-run
everything (an hour, downloads), and TEST cannot be re-run at all (single-use ledger, Part 34). So the TEST numbers would have to be
taken on trust.

### Defense line
"`python eval/rescore.py --final` rebuilds the whole TEST table in seconds from compact per-example results committed in git, through the
same frozen report code, and a test asserts every summary, interval and paired comparison is identical to the committed results."

---

## 4. The `requirements.lock` fix

### In plain words
- `requirements.lock` lists the **exact** version of every installed package (`pip freeze`), so a new install gets the same versions
  (rule 03: "record exact versions").
- An **editable install** (`pip install -e .`) installs the project from its folder, so code edits take effect without reinstalling.

### What was wrong
`pip freeze` also lists the project itself. Because the project was installed editable from a git checkout, the lock contained this line
(removed by `3ca1023`):

```text
-e git+ssh://git@github.com/mohamedassab1-etu-lgtm/pr-review-orchestrator.git@b7268d10...#egg=prreview
```

On a clean clone, `pip install -r requirements.lock` would try to clone the repository **over SSH** (fails without the owner's SSH key)
and pin it to an **old commit** `b7268d1` (the Phase 6 docs commit), not the code you just cloned. Install broken for everyone but the
author.

### The fix
Regenerated with `pip freeze --exclude-editable`, and a header (lines 1-3) that documents the two-step install:

```text
# Exact versions of every dependency (pip freeze --exclude-editable, Python 3.14, 2026-12-12).
# Install: pip install -r requirements.lock  then  pip install -e ".[dev,data,security,web]"
# The project itself is NOT listed here (it is installed from the checkout by the second command).
```

Step 1 installs the 125 pinned dependencies; step 2 installs the project from the checkout. `reproduce.sh` uses `--no-deps` in step 2
(everything is already pinned) and then `pip check`, which fails if any requirement is missing or conflicting.

Check it yourself: `grep -nE "git\+|^-e" requirements.lock` prints nothing.

### Defense line
"The lock file had captured our own editable SSH install pinned to an old commit, which broke any clean clone; it is now generated with
`--exclude-editable`, and the install is two documented steps verified by `pip check`."

---

## 5. `scripts/reproduce.sh` and `scripts/check.sh`

### `reproduce.sh`: does a stranger's install work?
A Bash script (86 lines) that does, in a temporary folder deleted at the end (`trap cleanup EXIT`, line 35):

```text
1/4  git clone the repository (or --working-tree: copy what the next commit would contain)
2/4  new venv; pip install -r requirements.lock; pip install --no-deps -e ".[dev,data,security,web]"; pip check
3/4  build the toy repo; prreview ingest; prreview review --mode none --no-llm on regress/ar1-cycle;
     assert verdict == "comment"
4/4  quick test subset: test_schemas, test_toy_repo, test_rescore, test_demo   (skip with --no-tests)
```

Key lines: `set -euo pipefail` (line 17: stop at the first failing command, treat unset variables as errors, and do not hide a failure
inside a pipe), and the assertion at line 76 (`assert final["verdict"] == "comment"`), which turns "it ran" into "it gave the expected
answer". The review runs with `--mode none --no-llm`: no Docker, no model, so the check is about installation, not about the machine's
services. Nothing from an analysed repository is executed (the review only parses the toy repo, line 16).

It needs network (pip). It was run once by the coding session in Phase 7c; it was **not** run while writing this part (it downloads and
installs about 125 packages, which is heavy for this laptop).

### `check.sh`: the quality gate
15 lines: `ruff check .`, `ruff format --check .`, `mypy src/prreview eval`, `pytest -q`, then "All checks passed." It activates the
project venv if none is active. Docker and real-LLM tests stay opt-in (comment, line 3). This is the same gate as the CLAUDE.md "default
checks", in one command.

### Defense line
"`reproduce.sh` proves a fresh clone installs from the lock and gives the expected verdict on a toy review; `check.sh` is the one-command
quality gate: lint, format, types and tests."

---

## 6. README.md and DOCS: what a reader finds

### README.md (rewritten in 7c)
Sections, in order: Contents, How it works (architecture diagram), Quick start, Web UI and demo kit, CLI commands, **Evaluation summary**
(TEST numbers, DEV marked as tuned), **How to reproduce** (the three levels of section 1), Security model, **Data used and what was cut**
(SWE-bench only; CodeReviewer, GitHub mining, B2, A3 to A5, deferred AR5/AR7/AR8 and OSV not done), **Limitations and threats to validity**,
Project layout, Licences, Documentation map.

Putting "what was cut" and "limitations" in the README, not only in the report, is the same honesty choice as the Evaluation page's caveat
box (Part 41).

### docs/DEMO.md: the 5-minute script
1. **Preflight, 15 minutes before**: Docker Desktop "Engine running", `systemctl is-active ollama`, `free -h`, `prreview demo check` (every
   line must be `[ok]`; a red line prints `[RED]` and its `fix:` underneath), warm the model, `prreview serve` from the project folder (the
   LLM cache is `.cache/llm` there), light theme, zoom 110 %.
2. **The script** (timed, with click path and words): About page diagram (0:00) → live "New import cycle" with LLM steps from the warmed
   cache (0:30) → "mixed: block" (1:30) → "Comment that talks to the AI" (2:15) → Evaluation page (3:00) → the seaborn false positive
   (4:15) → limits and `rescore` (4:45).
3. **Fallback plan**: (a) replay mode, which needs only `prreview serve`, no Docker, no Ollama; (b) a screen recording made the day before
   (`Win + Alt + R` or OBS), copied to a USB stick; (c) if even the UI fails, `eval/results/final_summary.md` and the screenshots.
4. **Likely questions**, each pointing to the `docs/learn` part that answers it.

> **Note for the coding session:** the last row of DEMO.md's question table points to `docs/WEB_API.md` "(Phase 7 part of `docs/learn`
> after `/teach 7`)". Those parts now exist: **Part 37** (web security) and **Part 40** (the `textContent` rule) are the ones to cite.
> DEMO.md is outside `docs/learn`, so this teaching session did not edit it.

---

## 7. Honest weaknesses

1. **Rescoring proves the scoring, not the detection.** It recomputes metrics from the committed detector outputs. If a committed compact
   file were wrong, rescoring would faithfully reproduce the wrong table. Checking detection itself needs level 3, which is possible on DEV
   but deliberately impossible on TEST.
2. **The compact files are plain text in git.** Someone could edit them by hand. The defense is git history (they were committed with the
   results in `3ca1023`, after the TEST commit `80c6f89`) and the fact that they match the raw runs they were exported from.
3. **The lock is tied to Python 3.14** (header line 1). Another Python version may need different wheels.
4. **`reproduce.sh` was run once**, by the coding session, and needs network; it is not part of `pytest -q`.
5. **The full re-run takes about an hour plus downloads**, and the injected benchmark branches must be regenerated into a scratch manifest
   and compared by SHA-256, which is more steps than a reader may want.

---

## 8. Your Phase 7 defense

### 60 seconds, out loud
> "Phase 7 turned the evaluated pipeline into something you can watch and check. A local FastAPI server, bound to loopback with a per-launch
> token, Host and Origin checks and a strict CSP, starts each review as a subprocess of the exact CLI we evaluated, so a crash or a cancel
> kills only the child, and it streams the existing trace as Server-Sent Events to drive the pipeline diagram. The frontend is plain
> JavaScript that inserts every piece of repository text with `textContent`, enforced by a test. The verdict, score, badges and graph on
> screen come only from the backend's evidence; nothing is computed by the page. For the demo we have seven deterministic scenarios,
> recorded replays that play through the same components, and a preflight checklist. A comment trying to hijack the LLM triage was obeyed
> 0 times in 5 runs, and could only lower one finding visibly anyway. Finally, `rescore.py --final` rebuilds the whole TEST table from
> committed per-example results in seconds, and a test asserts it is identical."

### Five likely questions (short answers)

| Question | Answer | Part |
|---|---|---|
| "Isn't a web server on your laptop a security risk?" | Loopback only, random token in a header, Host check (DNS rebinding), Origin check (CSRF), CSP, path and SHA allow-lists, secret scrubbing; reviews run as killable subprocesses. | 36, 37, 38 |
| "Why not call the pipeline directly inside the server?" | Crash isolation, clean cancel and timeout via process groups, and reuse of the exact evaluated CLI with no frozen code touched. | 38 |
| "A file name could contain HTML. What happens?" | It is inserted with `textContent`, so it shows as text; a test forbids `innerHTML`; the CSP blocks inline scripts as a last net. | 40 |
| "Is the replay a fake?" | It is a real recorded run played through the same components, labelled "REPLAY" on screen; the `cycle` one used a warm cache, so its timing is faster than a cold run. | 41, 42 |
| "How can I check your TEST numbers?" | `python eval/rescore.py --final`: 25 of 25 headline numbers identical in about 9 s, and the full summaries are asserted equal by a test. | 43 |

### Things to say before you are asked (they build trust)
- The "Write the summary" checkbox does nothing when the LLM is on (Part 38).
- Triage downgrades show as a badge and in evidence, not in the notices box (Part 41).
- Code comments **do** reach the triage prompt, inside `<untrusted>`; PR titles and descriptions never do (Part 42).
- The Toy `regress/sec-secret` chip was wrong and was fixed in `55cf8b4`, with a test that ties the UI table to the frozen one (Part 39).

---

## Check Questions

1. `rescore.py` writes its output to a temporary folder and calls the frozen `eval/report.generate_reports`. Why both choices?
2. What exactly was wrong with the old `requirements.lock`, and who would it have failed for?
3. A professor says: "Your rescore only re-adds numbers you already had. What does it really prove?" Give an honest answer.

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. **Temporary folder**: the committed `eval/results/` must never be overwritten (it is the record of the frozen TEST results), and rescoring
   must have no side effect; `git status --short eval/` stays empty. **Frozen report code**: rescoring must not introduce new metric code that
   could compute numbers differently; staging the compact files in the raw layout (`<run_id>/results.jsonl`) lets the exact code that produced
   the committed results run unchanged, so equality is meaningful. Exact equality is possible because the bootstrap is seeded (`seed=42`).
2. It contained `-e git+ssh://git@github.com/.../pr-review-orchestrator.git@b7268d10...#egg=prreview`, the project's own editable install
   captured by `pip freeze`. On a clean clone, `pip install -r requirements.lock` would try to clone over SSH (fails without the author's SSH key)
   and pin the project to the old commit `b7268d1` instead of the checked-out code. It would have failed for everyone except the author's own
   machine: the professor, a reviewer, a CI server. Fixed with `pip freeze --exclude-editable` and a two-step install.
3. It proves that the published table follows **exactly** from the committed per-example detector outputs through the frozen metric code: no
   number was edited by hand, no metric was computed differently, intervals and paired tests included. It does **not** prove the detector outputs
   themselves are correct; that is checked by the tests, the independent oracle (Part 27), and re-running on DEV (level 3). TEST cannot be re-run
   by design (single-use ledger), so rescoring is the strongest check available for TEST.

</details>

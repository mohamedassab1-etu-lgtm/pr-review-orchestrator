# EVALUATION.md — evaluation protocol

## Scope for the 2-week plan (overrides the sizes below)
The full protocol below is the long-term target. With 2 weeks (`docs/ROADMAP.md`), run this reduced version:
- **Types:** AR1, AR2/AR6, AR3, SEC + negative controls. AR5 and AR7 injections are deferred.
- **Size:** about 8–10 positives per type, at least as many negatives (~60–80 examples). Split 50/50 DEV/TEST by seed; TEST frozen.
- **Baselines:** B0, B1, B3 (B2 only if time remains). **Ablations:** A2, plus A1 if the Verifier was built. A3–A5 deferred.
- **Natural PRs and Cohen's kappa:** optional, only after the report is done.
- **Stability:** 3 reruns instead of 5.
- **LLM-as-judge:** optional; if skipped, report the grounding rate (checked by code) as the review-quality evidence.
- **CodeReviewer taxonomy:** optional, about 50 comments.
- **Kept as is:** labels by construction, DEV-only tuning, bootstrap CIs, paired comparisons, cached LLM calls, one YAML config per run.

## Research questions
RQ1 detection quality per type · RQ2 multi-agent vs single agent vs diff-only prompt · RQ3 value of verifier and
LLM triage · RQ4 cost/latency/scaling · RQ5 stability and review-text quality (grounding).

## Ground truth by construction (decision D7)
Labels come from how an example is created, never from our detectors.
| Type | Mutation | Label recorded |
|------|----------|----------------|
| AR1 | pick modules (u,v) with a path v→u and no edge u→v; insert `import v` in u | category, file, edge |
| AR2/AR6 | insert upward / layer-skipping import according to `architecture.yaml` | category, file, edge, layers |
| AR3 | add 10–15 internal imports (used trivially) to one module | category, file, k |
| AR5 *(deferred)* | paste a generated 150-line deeply nested function, or add 6 unrelated responsibilities | category, file, function |
| AR7 *(deferred)* | remove/rename a widely used public function without updating callers | category, symbol, #callers |
| SEC | insert one of ~15 vulnerable templates (SQL concat, `shell=True`, unsafe `yaml.load`, `eval`, hard-coded token, weak hash) | category, file, CWE |
| Controls | neutral mutations (rename local var, reformat, docstring, same-layer import move) and unmodified real PRs | no regression |
Validity: mutated file must still parse (no ERROR nodes), edit minimal, label unambiguous, one regression per example.
Size (full target): 10–15 positives per type, at least as many negatives (~150–250 examples). Split 50/50 DEV/TEST by seed;
TEST frozen. Cross-check injected cycles/layers with `import-linter` (validates the injector, not the detector).
Supplement (optional): ~30 natural PRs mined from GitHub (architecture keywords in review comments; "Revert" PRs), manually
annotated by two people (Cohen's kappa). Freeze as JSON (repo URL, base SHA, head SHA, PR number, comments).

## Datasets role
SWE-bench: realistic (repo, base, head) triples (head = base + gold patch), host for injections, scale/cost/false-positive
tests. CodeReviewer: taxonomy mining (comments → share about design), review-quality rubric, quality-estimation proxy;
hunk-level so it cannot evaluate the Dependency Analyst. No BLEU/ROUGE against human comments.

## Metrics
Per-type precision/recall/F1 (TP: category matches and location in mutated file; for edges, the edge matches) ·
false positives per clean PR (severity ≥ medium) · hit@3 · verdict accuracy + confusion matrix · impact-score ROC-AUC ·
grounding rate (evidence re-checked by tools; target 100 %) · cost (tokens, USD estimate) and latency p50/p95 ·
stability (reruns, Jaccard of finding-id sets).

## Baselines and ablations
B0 zero-shot LLM on the diff · B1 tools only (no LLM) · B2 single agent with all tools (same budget) · B3 full system.
A1 no verifier · A2 no LLM triage · A3 same small model everywhere vs routed models · A4 no graph context (diff only for
dependency analyst) · A5 no architecture config.

## LLM-as-judge (review quality only)
Binary rubric, one report at a time, code sums points:
`verdict_matches_findings`, `every_finding_has_location_and_evidence`, `no_claim_absent_from_tool_output`,
`suggestion_is_actionable`, `summary_is_concise_and_accurate`. Validate the judge: two humans score 20 reports and
agreement is reported. Never 1–5 scores or pairwise "which is better" (position bias).

## Statistics and hygiene
Bootstrap CIs (1,000 resamples over PRs); paired comparisons on the same PRs (McNemar or paired differences with
intervals); with ~100 test items small differences are noise, say so; report negative results. One YAML config per run;
save traces and final reviews; cache LLM calls by hash(prompt, model, params); fix seeds; commit benchmark files.
Threshold tuning on DEV only.

## Final protocol (frozen before DEV tuning and any TEST run)

1. **Per-type table and reconciliation (`"other"` row):**
   - Headline per-type Precision / Recall / F1 covers the 6 labeled benchmark types (`AR1_cycle`, `AR2_layer_violation`, `AR3_coupling`, `AR6_bypass`, `SEC_sast`, `SEC_secret`).
   - Any finding of severity >= `medium` in an unlabeled category (notably `AR4_blast_radius` and `DEBT_complexity`; `DEBT_untested` excluded and reported separately) is tallied in an explicit **`other`** row so false-positive counts reconcile exactly: `micro FP = sum(labeled FP) + other.fp`.
   - `micro` P / R / F1 sums `TP` and `FN` across the 6 labeled types and `FP` across ALL categories (`>= medium`, excluding `DEBT_untested`); `macro` P / R / F1 is the unweighted mean across the 6 labeled types.
2. **Strict vs cluster-aware matching:**
   - **Headline** recall/F1 uses **strict** primary-finding matching (`finding.category == label.category`, normalized path matches, and for edge types the labeled edge is present in non-verifier evidence).
   - **Cluster-aware** recall is reported side by side: a labeled category also counts as detected when preserved inside a merged finding's evidence (`tool == "merge"` `members` or merged category evidence such as `layer_violation` / `layer_bypass` / `cycle` on the same edge and file).
3. **False positives per negative control (with and without AR4):**
   - Headline `FP / negative` counts ALL findings of severity >= `medium` (excluding `DEBT_untested`) on negative controls divided by the number of negative controls.
   - `FP / negative (AR4 advisory)` is reported side by side excluding `AR4_blast_radius`. `DEBT_untested` on negatives is always reported as a separate rate.
4. **Per-example correctness & paired bootstrap comparisons:**
   - Binary per-example `correct` is `True` iff a positive example yields a strict match for its labeled regression, or a negative control yields zero findings of severity >= `medium` other than `DEBT_untested`.
   - Config-vs-config comparisons (`B3 - B1`, `B3 - A1`, `B3 - A2`, `B3 - B0`) compute paired differences (`1,000` PR-level bootstrap resamples, fixed `seed = 42`) with 95% confidence intervals on exact matched examples.
5. **Verdict confusion & error dump:**
   - Every report prints all strict false negatives, all >= `medium` false positives (excluding `DEBT_untested`), and all **verdict errors** (where `predicted_verdict` fails `expected_min_verdict`).
6. **Known benchmark limitations (stated explicitly):**
   - `AR4_blast_radius` has **no labeled positives** in the injection benchmark (validated only by the synthetic toy-repo exit test).
   - `flask` (`pallets/flask`) accounts for 16 of the 48 benchmark examples (due to clean module/layer structure and gold PR coverage).
   - 24 examples per split (`DEV=24`, `TEST=24`) produce wide bootstrap confidence intervals; small differences are interpreted cautiously.
   - All positive benchmark regressions are synthetic mutations (mitigated by 8 real SWE-bench gold-PR negatives and 40% intentional `SEC_sast` circularity controls).
   - On DEV, `B1`, `B3`, `A1`, and `A2` produced identical detection metrics (`11/11` verifiable findings confirmed by the Verifier, `0` true-positive SAST findings downgraded by LLM triage), so the `A1`/`A2` ablations are expected to show no detection difference on clean tool-backed runs; the value of the **Verifier** is **grounding** against unverified or tampered claims (see `eval/results/verifier_stress.md`), and the value of the **LLM steps** (explainer, triage rationale, synthesizer) is **readability**, not detection.
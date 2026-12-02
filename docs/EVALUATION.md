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
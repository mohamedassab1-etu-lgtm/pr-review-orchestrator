---
trigger: always_on
description: Testing rules and evaluation rules (no circular labels, frozen test split, reproducibility)
---
# Testing rules
- Every tool/analyser has unit tests. Use tiny fixture repos in `tests/fixtures/toy_repo_*` with known structure
  (layered package, planted cycle, planted layer violation, planted vulnerability, harmless branches).
- Tests never use the network and never call a real LLM. Use `FakeLLM` (returns canned JSON) to test
  prompts-to-schema flow, retry-on-invalid-JSON, and fallback behaviour.
- Add a test for each failure policy: tool crash, timeout, invalid LLM JSON, budget exceeded, oversized PR.
- Golden files for graph deltas and reports; update them deliberately, never to make a test pass blindly.
- Cross-check the layer/cycle detector against `import-linter` on a sample (independent oracle).
- A task is not done until `pytest -q` and `ruff check .` pass.

# Evaluation rules (decision D7)
- Ground truth comes from how an example was CREATED (mutation injection) or from manual annotation, never from our
  own detectors (that would be circular).
- Dev/test split is 50/50, fixed by a seed and committed. Tune thresholds, weights and prompts on DEV only.
  Run the TEST split once per final configuration. Never look at test failures to tune.
- Every run is described by a YAML config (models, temperatures, thresholds, tool versions, seed) saved next to
  its results, traces and final reviews. Cache LLM calls by hash(prompt, model, params).
- Metrics: per-type precision/recall/F1, false positives per clean PR, hit@3, verdict accuracy, impact-score AUC,
  grounding rate (target 100 %), cost/latency (p50/p95), stability (Jaccard over 5 reruns).
- Report bootstrap confidence intervals (1,000 resamples over PRs) and paired comparisons across configurations.
- LLM-as-judge: binary 0/1 rubric, one report at a time, code sums points; never 1-5 scores or pairwise order
  comparisons (position bias).
- Full definitions: `docs/EVALUATION.md`.

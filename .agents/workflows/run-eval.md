---
description: Run an evaluation configuration on the dev split and record results reproducibly
---
# /run-eval <config file>
1. Confirm the config YAML (models, temperatures, thresholds, tool versions, seed). Refuse to start without it.
2. Confirm the split: DEV unless I explicitly say the configuration is final and frozen. Never tune on TEST.
3. Run the benchmark (`eval/run_benchmark.py`) with LLM caching on. Respect the token budget.
4. Save results, traces and final reviews under `reports/<date>_<config-name>/`.
5. Compute metrics with code: per-type P/R/F1, false positives per clean PR, hit@3, verdict accuracy, impact AUC,
   grounding rate, cost and latency p50/p95. Bootstrap confidence intervals (1,000 resamples).
6. Summarise in a table and list the 10 worst failures with their cause (error analysis).
7. Update `docs/PROGRESS.md`. Do not change thresholds in the same step.

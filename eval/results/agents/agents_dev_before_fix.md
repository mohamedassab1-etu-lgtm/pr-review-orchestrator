# Agent mode against the default rules, DEV split (24 examples)

Same analyser output for both modes. DEV only: these numbers are not comparable with TEST.

| Measure | Default rules | Agents |
|---|---|---|
| Micro F1 | 0.963 | 0.963 |
| Macro F1 | 0.967 | 0.967 |
| False positives per clean PR | 0.000 | 0.000 |
| Verdict accuracy | 0.958 | 0.958 |
| Impact score AUC | 0.961 | 0.971 |

Agent runs by status: {'ok': 24}.
Severity changes: 8 accepted, 0 refused.
New problems: 1 confirmed by code, 0 not confirmed, 0 already known.

Verdicts changed by the agents:

- none

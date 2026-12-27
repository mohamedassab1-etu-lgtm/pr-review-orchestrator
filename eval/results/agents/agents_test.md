# Agent mode against the default rules, TEST split (24 examples)

Same analyser output for both modes. One run, commit 01fb811.

| Measure | Default rules | Agents |
|---|---|---|
| Micro F1 | 0.966 | 0.966 |
| Macro F1 | 1.000 | 1.000 |
| False positives per clean PR | 0.100 | 0.100 |
| Verdict accuracy | 1.000 | 1.000 |
| Impact score AUC | 0.993 | 0.993 |

Agent runs by status: {'ok': 24}.
Severity changes: 5 accepted, 0 refused.
New problems: 0 confirmed by code, 3 not confirmed, 0 already known.

Verdicts changed by the agents:

- none

# Agent mode against the default rules, DEV split (24 examples)

Same analyser output for both modes. DEV only: these numbers are not comparable with TEST.

| Measure | Default rules | Agents |
|---|---|---|
| Micro F1 | 0.963 | 1.000 |
| Macro F1 | 0.967 | 1.000 |
| False positives per clean PR | 0.000 | 0.000 |
| Verdict accuracy | 0.958 | 0.875 |
| Impact score AUC | 0.961 | 1.000 |

Agent runs by status: {'ok': 24}.
Severity changes: 9 accepted, 0 refused.
New problems: 2 confirmed by code, 4 not confirmed, 0 already known.

Verdicts changed by the agents:

- ar1_cycle_03_flask (AR1_cycle): request_changes -> comment
- ar6_bypass_02_flask (AR6_bypass): request_changes -> comment
- sec_sast_05_flask (SEC_sast): approve -> comment

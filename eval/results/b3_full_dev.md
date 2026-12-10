# Evaluation Report: `b3_full_dev`

## Headline Metrics (Strict Primary Match)
- Examples: 24 (errors: 0)
- Micro P / R / F1 (6 labeled TP/FN, all >=medium FP incl `other`, excl `DEBT_untested`): 1.000 / 0.929 / 0.963 (95% CI [0.867, 1.000])
- Macro P / R / F1 (mean over 6 labeled types): 1.000 / 0.944 / 0.967
- Cluster-aware overall recall (primary or cluster Evidence): 0.929
- Paired example accuracy (strict positive or clean negative): 0.958
- FP / negative (headline, AR4 included, excl `DEBT_untested`): 0.000 (95% CI [0.000, 0.000])
- FP / negative (AR4 advisory side-by-side, excl `AR4` & `DEBT_untested`): 0.000 (95% CI [0.000, 0.000])
- `DEBT_untested` rate on negatives (reported separately): 1.000
- Hit@3: 0.929
- Verdict accuracy: 0.958 (95% CI [0.875, 1.000])
- Impact-score ROC-AUC: 0.9607
- Grounding rate: 1.000 (11/11 confirmed, 0 downgraded, 0 dropped)
- Latency p50 / p95: 3.85s / 35.21s
- LLM usage: calls=2, tokens_in=1141, tokens_out=96

## Per-Type Breakdown

| Category | TP | FP | FN | Precision | Recall | F1 | Cluster Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| AR1_cycle | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR2_layer_violation | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR3_coupling | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR6_bypass | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| SEC_sast | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 | 0.667 |
| SEC_secret | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| other (none) | 0 | 0 | 0 | — | — | — | — |

## Verdict Confusion Matrix

```json
{
  "approve_or_comment": {
    "approve": 10
  },
  "comment": {
    "comment": 4
  },
  "request_changes": {
    "approve": 1,
    "block": 1,
    "request_changes": 8
  }
}
```

## Error Analysis Dump (FN=1, FP=0, VerdictErrors=1)

### False Negatives
- `sec_sast_05_flask` (flask, SEC_sast, expected `SEC_sast` in `src/flask/app.py`, tmpl=`ctrl_sast_os_popen`, verdict=`approve`, impact=2): findings=[{'id': 'DEBT_untested:a3c6e4366f079604', 'category': 'DEBT_untested', 'severity': 'low', 'path': 'src/flask/app.py'}]

### False Positives (>= medium, excluding DEBT_untested)
- None

### Verdict Errors
- `sec_sast_05_flask` (flask, SEC_sast, expected_min=`request_changes`, predicted=`approve`, impact=2, tmpl=`ctrl_sast_os_popen`)

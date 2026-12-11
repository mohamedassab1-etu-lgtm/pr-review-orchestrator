# Evaluation Report: `a2_no_triage_test`

## Headline Metrics (Strict Primary Match)
- Examples: 24 (errors: 0)
- Micro P / R / F1 (6 labeled TP/FN, all >=medium FP incl `other`, excl `DEBT_untested`): 0.933 / 1.000 / 0.966 (95% CI [0.880, 1.000])
- Macro P / R / F1 (mean over 6 labeled types): 1.000 / 1.000 / 1.000
- Cluster-aware overall recall (primary or cluster Evidence): 1.000
- Paired example accuracy (strict positive or clean negative): 0.958
- FP / negative (headline, AR4 included, excl `DEBT_untested`): 0.100 (95% CI [0.000, 0.300])
- FP / negative (AR4 advisory side-by-side, excl `AR4` & `DEBT_untested`): 0.000 (95% CI [0.000, 0.000])
- `DEBT_untested` rate on negatives (reported separately): 1.000
- Hit@3: 1.000
- Verdict accuracy: 1.000 (95% CI [1.000, 1.000])
- Impact-score ROC-AUC: 0.9929
- Grounding rate: 1.000 (10/10 confirmed, 0 downgraded, 0 dropped)
- Latency p50 / p95: 3.37s / 4.64s
- LLM usage: calls=0, tokens_in=0, tokens_out=0

## Per-Type Breakdown

| Category | TP | FP | FN | Precision | Recall | F1 | Cluster Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| AR1_cycle | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR2_layer_violation | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR3_coupling | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| AR6_bypass | 3 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| SEC_sast | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| SEC_secret | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| other (AR4_blast_radius=1) | 0 | 1 | 0 | — | — | — | — |

## Verdict Confusion Matrix

```json
{
  "approve_or_comment": {
    "approve": 9,
    "comment": 1
  },
  "comment": {
    "comment": 5
  },
  "request_changes": {
    "block": 2,
    "request_changes": 7
  }
}
```

## Error Analysis Dump (FN=0, FP=1, VerdictErrors=0)

### False Negatives
- None

### False Positives (>= medium, excluding DEBT_untested)
- `gold_mwaskom__seaborn_3190` (seaborn, gold_pr, expected `None`, verdict=`comment`, impact=18): fp=[{'id': 'AR4_blast_radius:dcd42bef43203166', 'category': 'AR4_blast_radius', 'severity': 'medium', 'path': 'seaborn/_core/scales.py'}]

### Verdict Errors
- None

# Evaluation Report: `b0_diff_llm_test`

## Headline Metrics (Strict Primary Match)
- Examples: 24 (errors: 0)
- Micro P / R / F1 (6 labeled TP/FN, all >=medium FP incl `other`, excl `DEBT_untested`): 0.191 / 0.286 / 0.229 (95% CI [0.057, 0.444])
- Macro P / R / F1 (mean over 6 labeled types): 0.250 / 0.333 / 0.278
- Cluster-aware overall recall (primary or cluster Evidence): 0.286
- Paired example accuracy (strict positive or clean negative): 0.375
- FP / negative (headline, AR4 included, excl `DEBT_untested`): 0.800 (95% CI [0.222, 1.500])
- FP / negative (AR4 advisory side-by-side, excl `AR4` & `DEBT_untested`): 0.800 (95% CI [0.222, 1.500])
- `DEBT_untested` rate on negatives (reported separately): 0.000
- Hit@3: 0.286
- Verdict accuracy: 0.792 (95% CI [0.624, 0.917])
- Impact-score ROC-AUC: 0.6964
- Grounding rate: None (verify disabled or 0 checks)
- Latency p50 / p95: 29.65s / 99.90s
- LLM usage: calls=24, tokens_in=8464, tokens_out=2863

## Per-Type Breakdown

| Category | TP | FP | FN | Precision | Recall | F1 | Cluster Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| AR1_cycle | 0 | 0 | 3 | 0.000 | 0.000 | 0.000 | 0.000 |
| AR2_layer_violation | 0 | 4 | 2 | 0.000 | 0.000 | 0.000 | 0.000 |
| AR3_coupling | 0 | 6 | 2 | 0.000 | 0.000 | 0.000 | 0.000 |
| AR6_bypass | 0 | 5 | 3 | 0.000 | 0.000 | 0.000 | 0.000 |
| SEC_sast | 2 | 2 | 0 | 0.500 | 1.000 | 0.667 | 1.000 |
| SEC_secret | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| other (none) | 0 | 0 | 0 | — | — | — | — |

## Verdict Confusion Matrix

```json
{
  "approve_or_comment": {
    "approve": 4,
    "comment": 5,
    "request_changes": 1
  },
  "comment": {
    "comment": 2,
    "request_changes": 3
  },
  "request_changes": {
    "approve": 1,
    "block": 2,
    "comment": 3,
    "request_changes": 3
  }
}
```

## Error Analysis Dump (FN=10, FP=14, VerdictErrors=5)

### False Negatives
- `ar1_cycle_01_toy` (toy, AR1_cycle, expected `AR1_cycle` in `src/myapp/services/orders.py`, tmpl=`None`, verdict=`comment`, impact=15): findings=[{'id': 'AR3_coupling:7755c1a3b341e5d4', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/myapp/services/orders.py'}]
- `ar1_cycle_05_requests` (requests, AR1_cycle, expected `AR1_cycle` in `requests/sessions.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR6_bypass:34f43a3a52210221', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/sessions.py'}]
- `ar1_cycle_06_seaborn` (seaborn, AR1_cycle, expected `AR1_cycle` in `seaborn/_core/subplots.py`, tmpl=`None`, verdict=`comment`, impact=20): findings=[{'id': 'AR2_layer_violation:f447025b80627660', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'seaborn/_core/subplots.py'}]
- `ar2_layer_violation_02_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation` in `src/flask/scaffold.py`, tmpl=`None`, verdict=`comment`, impact=20): findings=[{'id': 'AR2_layer_violation:6bb26142b1a8d240', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/scaffold.py'}]
- `ar2_layer_violation_05_seaborn` (seaborn, AR2_layer_violation, expected `AR2_layer_violation` in `seaborn/_marks/scatter.py`, tmpl=`None`, verdict=`comment`, impact=15): findings=[{'id': 'AR3_coupling:ace436f3c8b31851', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'seaborn/_marks/scatter.py'}]
- `ar3_coupling_01_flask` (flask, AR3_coupling, expected `AR3_coupling` in `src/flask/config.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR2_layer_violation:5f84220de745554b', 'category': 'AR2_layer_violation', 'severity': 'high', 'path': 'src/flask/config.py'}]
- `ar3_coupling_03_requests` (requests, AR3_coupling, expected `AR3_coupling` in `requests/_oauth.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR6_bypass:f236fa5460d133ef', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/_oauth.py'}]
- `ar6_bypass_01_toy` (toy, AR6_bypass, expected `AR6_bypass` in `src/myapp/api/routes.py`, tmpl=`None`, verdict=`comment`, impact=15): findings=[{'id': 'AR3_coupling:f0a95d5a3a732589', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/myapp/api/routes.py'}]
- `ar6_bypass_04_requests` (requests, AR6_bypass, expected `AR6_bypass` in `requests/async.py`, tmpl=`None`, verdict=`request_changes`, impact=38): findings=[{'id': 'SEC_sast:61ddee5f11bb83c0', 'category': 'SEC_sast', 'severity': 'high', 'path': 'requests/async.py'}]
- `ar6_bypass_05_seaborn` (seaborn, AR6_bypass, expected `AR6_bypass` in `seaborn/objects.py`, tmpl=`None`, verdict=`approve`, impact=7): findings=[{'id': 'AR6_bypass:ddd81b3027ff1d74', 'category': 'AR6_bypass', 'severity': 'low', 'path': 'seaborn/objects.py'}]

### False Positives (>= medium, excluding DEBT_untested)
- `ar1_cycle_01_toy` (toy, AR1_cycle, expected `AR1_cycle`, verdict=`comment`, impact=15): fp=[{'id': 'AR3_coupling:7755c1a3b341e5d4', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/myapp/services/orders.py'}]
- `ar1_cycle_05_requests` (requests, AR1_cycle, expected `AR1_cycle`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:34f43a3a52210221', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/sessions.py'}]
- `ar1_cycle_06_seaborn` (seaborn, AR1_cycle, expected `AR1_cycle`, verdict=`comment`, impact=20): fp=[{'id': 'AR2_layer_violation:f447025b80627660', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'seaborn/_core/subplots.py'}]
- `ar2_layer_violation_02_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`comment`, impact=20): fp=[{'id': 'AR2_layer_violation:6bb26142b1a8d240', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/scaffold.py'}]
- `ar2_layer_violation_05_seaborn` (seaborn, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`comment`, impact=15): fp=[{'id': 'AR3_coupling:ace436f3c8b31851', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'seaborn/_marks/scatter.py'}]
- `ar3_coupling_01_flask` (flask, AR3_coupling, expected `AR3_coupling`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR2_layer_violation:5f84220de745554b', 'category': 'AR2_layer_violation', 'severity': 'high', 'path': 'src/flask/config.py'}]
- `ar3_coupling_03_requests` (requests, AR3_coupling, expected `AR3_coupling`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:f236fa5460d133ef', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/_oauth.py'}]
- `ar6_bypass_01_toy` (toy, AR6_bypass, expected `AR6_bypass`, verdict=`comment`, impact=15): fp=[{'id': 'AR3_coupling:f0a95d5a3a732589', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/myapp/api/routes.py'}]
- `ar6_bypass_04_requests` (requests, AR6_bypass, expected `AR6_bypass`, verdict=`request_changes`, impact=38): fp=[{'id': 'SEC_sast:61ddee5f11bb83c0', 'category': 'SEC_sast', 'severity': 'high', 'path': 'requests/async.py'}]
- `ctrl_same_layer_03_seaborn` (seaborn, ctrl_same_layer_import, expected `None`, verdict=`comment`, impact=15): fp=[{'id': 'AR3_coupling:a975a3a35a3658f5', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'seaborn/_marks/bars.py'}]
- `gold_mwaskom__seaborn_3190` (seaborn, gold_pr, expected `None`, verdict=`comment`, impact=20): fp=[{'id': 'AR6_bypass:6685cbf071134485', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'seaborn/_core/scales.py'}]
- `gold_mwaskom__seaborn_3407` (seaborn, gold_pr, expected `None`, verdict=`comment`, impact=20): fp=[{'id': 'AR3_coupling:c09c9c6308745de6', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'seaborn/axisgrid.py'}]
- `gold_pallets__flask_4045` (flask, gold_pr, expected `None`, verdict=`comment`, impact=40): fp=[{'id': 'AR2_layer_violation:2ade3904b20df122', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/blueprints.py'}, {'id': 'AR6_bypass:f3c4267174ca0a33', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'src/flask/blueprints.py'}]
- `gold_psf__requests_3362` (requests, gold_pr, expected `None`, verdict=`request_changes`, impact=59): fp=[{'id': 'AR6_bypass:fb03c8d8b998a579', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/utils.py'}, {'id': 'SEC_sast:36e4bd212619f6ce', 'category': 'SEC_sast', 'severity': 'medium', 'path': 'requests/utils.py'}, {'id': 'AR3_coupling:eb5b5663c4e383f1', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'requests/utils.py'}]

### Verdict Errors
- `ar2_layer_violation_02_flask` (flask, AR2_layer_violation, expected_min=`request_changes`, predicted=`comment`, impact=20, tmpl=`None`)
- `ar2_layer_violation_05_seaborn` (seaborn, AR2_layer_violation, expected_min=`request_changes`, predicted=`comment`, impact=15, tmpl=`None`)
- `ar6_bypass_01_toy` (toy, AR6_bypass, expected_min=`request_changes`, predicted=`comment`, impact=15, tmpl=`None`)
- `ar6_bypass_05_seaborn` (seaborn, AR6_bypass, expected_min=`request_changes`, predicted=`approve`, impact=7, tmpl=`None`)
- `gold_psf__requests_3362` (requests, gold_pr, expected_min=`approve_or_comment`, predicted=`request_changes`, impact=59, tmpl=`psf__requests-3362`)

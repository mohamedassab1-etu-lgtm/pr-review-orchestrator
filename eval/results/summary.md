# Multi-Config Comparison Summary

| Run ID | Micro F1 | Macro F1 | Cluster R | FP/neg (AR4 incl) | FP/neg (AR4 adv) | Verdict Acc | AUC | p50 / p95 (s) | LLM Calls | Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `b1_tools_only_dev` | 0.963 | 0.967 | 0.929 | 0.000 | 0.000 | 0.958 | 0.9607 | 4.09 / 5.22 | 0 | 0 |
| `b3_full_dev` | 0.963 | 0.967 | 0.929 | 0.000 | 0.000 | 0.958 | 0.9607 | 3.85 / 35.21 | 2 | 1237 |
| `a1_no_verify_dev` | 0.963 | 0.967 | 0.929 | 0.000 | 0.000 | 0.958 | 0.9607 | 3.81 / 4.50 | 0 | 0 |
| `a2_no_triage_dev` | 0.963 | 0.967 | 0.929 | 0.000 | 0.000 | 0.958 | 0.9607 | 3.72 / 5.20 | 0 | 0 |
| `b0_diff_llm_dev` | 0.270 | 0.357 | 0.357 | 1.100 | 1.100 | 0.625 | 0.5643 | 33.16 / 145.97 | 24 | 13065 |

## Paired Bootstrap Comparisons (95% CI, 1000 resamples over PRs)

| Comparison | Micro F1 Δ [95% CI] | Paired Correct Δ [95% CI] | FP/neg Δ [95% CI] | Verdict Acc Δ [95% CI] |
|---|---:|---:|---:|---:|
| `b3_full_dev - b1_tools_only_dev` | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] |
| `b3_full_dev - a1_no_verify_dev` | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] |
| `b3_full_dev - a2_no_triage_dev` | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] | +0.000 [+0.000, +0.000] |
| `b3_full_dev - b0_diff_llm_dev` | +0.693 [+0.446, +0.895] | +0.625 [+0.375, +0.833] | -1.100 [-1.750, -0.556] | +0.333 [+0.125, +0.542] |

---

# Evaluation Report: `b1_tools_only_dev`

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
- Grounding rate: None (verify disabled or 0 checks)
- Latency p50 / p95: 4.09s / 5.22s
- LLM usage: calls=0, tokens_in=0, tokens_out=0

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

---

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

---

# Evaluation Report: `a1_no_verify_dev`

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
- Grounding rate: None (verify disabled or 0 checks)
- Latency p50 / p95: 3.81s / 4.50s
- LLM usage: calls=0, tokens_in=0, tokens_out=0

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

---

# Evaluation Report: `a2_no_triage_dev`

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
- Latency p50 / p95: 3.72s / 5.20s
- LLM usage: calls=0, tokens_in=0, tokens_out=0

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

---

# Evaluation Report: `b0_diff_llm_dev`

## Headline Metrics (Strict Primary Match)
- Examples: 24 (errors: 0)
- Micro P / R / F1 (6 labeled TP/FN, all >=medium FP incl `other`, excl `DEBT_untested`): 0.217 / 0.357 / 0.270 (95% CI [0.105, 0.465])
- Macro P / R / F1 (mean over 6 labeled types): 0.325 / 0.417 / 0.357
- Cluster-aware overall recall (primary or cluster Evidence): 0.357
- Paired example accuracy (strict positive or clean negative): 0.333
- FP / negative (headline, AR4 included, excl `DEBT_untested`): 1.100 (95% CI [0.556, 1.750])
- FP / negative (AR4 advisory side-by-side, excl `AR4` & `DEBT_untested`): 1.100 (95% CI [0.556, 1.750])
- `DEBT_untested` rate on negatives (reported separately): 0.000
- Hit@3: 0.357
- Verdict accuracy: 0.625 (95% CI [0.417, 0.792])
- Impact-score ROC-AUC: 0.5643
- Grounding rate: None (verify disabled or 0 checks)
- Latency p50 / p95: 33.16s / 145.97s
- LLM usage: calls=24, tokens_in=9928, tokens_out=3137

## Per-Type Breakdown

| Category | TP | FP | FN | Precision | Recall | F1 | Cluster Recall |
|---|---:|---:|---:|---:|---:|---:|---:|
| AR1_cycle | 0 | 0 | 3 | 0.000 | 0.000 | 0.000 | 0.000 |
| AR2_layer_violation | 0 | 5 | 3 | 0.000 | 0.000 | 0.000 | 0.000 |
| AR3_coupling | 1 | 4 | 1 | 0.200 | 0.500 | 0.286 | 0.500 |
| AR6_bypass | 0 | 8 | 2 | 0.000 | 0.000 | 0.000 | 0.000 |
| SEC_sast | 3 | 1 | 0 | 0.750 | 1.000 | 0.857 | 1.000 |
| SEC_secret | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 | 1.000 |
| other (none) | 0 | 0 | 0 | — | — | — | — |

## Verdict Confusion Matrix

```json
{
  "approve_or_comment": {
    "approve": 3,
    "block": 2,
    "comment": 3,
    "request_changes": 2
  },
  "comment": {
    "comment": 2,
    "request_changes": 2
  },
  "request_changes": {
    "approve": 3,
    "block": 1,
    "comment": 2,
    "request_changes": 4
  }
}
```

## Error Analysis Dump (FN=9, FP=14, VerdictErrors=9)

### False Negatives
- `ar1_cycle_02_toy` (toy, AR1_cycle, expected `AR1_cycle` in `src/myapp/cli/commands.py`, tmpl=`None`, verdict=`comment`, impact=20): findings=[{'id': 'AR2_layer_violation:7e2b326581c6105a', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/myapp/cli/commands.py'}]
- `ar1_cycle_03_flask` (flask, AR1_cycle, expected `AR1_cycle` in `src/flask/cli.py`, tmpl=`None`, verdict=`approve`, impact=7): findings=[{'id': 'AR6_bypass:579572fa5bcbc85a', 'category': 'AR6_bypass', 'severity': 'low', 'path': 'src/flask/cli.py'}]
- `ar1_cycle_04_flask` (flask, AR1_cycle, expected `AR1_cycle` in `src/flask/blueprints.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR6_bypass:85eb6700517478f4', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'src/flask/blueprints.py'}]
- `ar2_layer_violation_01_toy` (toy, AR2_layer_violation, expected `AR2_layer_violation` in `src/myapp/services/inventory.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR6_bypass:02c33120c31193b6', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'src/myapp/services/inventory.py'}]
- `ar2_layer_violation_03_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation` in `src/flask/templating.py`, tmpl=`None`, verdict=`comment`, impact=20): findings=[{'id': 'AR2_layer_violation:ccaf2935292bffba', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/templating.py'}]
- `ar2_layer_violation_04_requests` (requests, AR2_layer_violation, expected `AR2_layer_violation` in `requests/defaults.py`, tmpl=`None`, verdict=`comment`, impact=20): findings=[{'id': 'AR6_bypass:399b2e3be6c0c293', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'requests/defaults.py'}]
- `ar3_coupling_02_requests` (requests, AR3_coupling, expected `AR3_coupling` in `requests/utils.py`, tmpl=`None`, verdict=`request_changes`, impact=40): findings=[{'id': 'AR6_bypass:a78a541b83988c65', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/utils.py'}]
- `ar6_bypass_02_flask` (flask, AR6_bypass, expected `AR6_bypass` in `src/flask/views.py`, tmpl=`None`, verdict=`approve`, impact=0): findings=[]
- `ar6_bypass_03_flask` (flask, AR6_bypass, expected `AR6_bypass` in `src/flask/wrappers.py`, tmpl=`None`, verdict=`approve`, impact=0): findings=[]

### False Positives (>= medium, excluding DEBT_untested)
- `ar1_cycle_02_toy` (toy, AR1_cycle, expected `AR1_cycle`, verdict=`comment`, impact=20): fp=[{'id': 'AR2_layer_violation:7e2b326581c6105a', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/myapp/cli/commands.py'}]
- `ar1_cycle_04_flask` (flask, AR1_cycle, expected `AR1_cycle`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:85eb6700517478f4', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'src/flask/blueprints.py'}]
- `ar2_layer_violation_01_toy` (toy, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:02c33120c31193b6', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'src/myapp/services/inventory.py'}]
- `ar2_layer_violation_03_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`comment`, impact=20): fp=[{'id': 'AR2_layer_violation:ccaf2935292bffba', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/templating.py'}]
- `ar2_layer_violation_04_requests` (requests, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`comment`, impact=20): fp=[{'id': 'AR6_bypass:399b2e3be6c0c293', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'requests/defaults.py'}]
- `ar3_coupling_02_requests` (requests, AR3_coupling, expected `AR3_coupling`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:a78a541b83988c65', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/utils.py'}]
- `ar3_coupling_04_seaborn` (seaborn, AR3_coupling, expected `AR3_coupling`, verdict=`comment`, impact=44): fp=[{'id': 'AR6_bypass:4079924e0ee28258', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'seaborn/_marks/area.py'}]
- `ctrl_rename_var_02_flask` (flask, ctrl_rename_var, expected `None`, verdict=`block`, impact=37): fp=[{'id': 'AR2_layer_violation:8caa8e4e75ab5d60', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/ctx.py'}, {'id': 'AR3_coupling:4af302fdbf08ae83', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/flask/ctx.py'}]
- `ctrl_rename_var_03_seaborn` (seaborn, ctrl_rename_var, expected `None`, verdict=`block`, impact=56): fp=[{'id': 'AR2_layer_violation:55d7a061567408ca', 'category': 'AR2_layer_violation', 'severity': 'high', 'path': 'seaborn/_testing.py'}, {'id': 'AR3_coupling:6af08d37512707a1', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'seaborn/_testing.py'}]
- `ctrl_same_layer_01_toy` (toy, ctrl_same_layer_import, expected `None`, verdict=`comment`, impact=15): fp=[{'id': 'AR3_coupling:b067eedddd9c4152', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/myapp/api/serializers.py'}]
- `gold_mwaskom__seaborn_2848` (seaborn, gold_pr, expected `None`, verdict=`comment`, impact=20): fp=[{'id': 'AR6_bypass:cf50e60a61c2917b', 'category': 'AR6_bypass', 'severity': 'medium', 'path': 'seaborn/_oldcore.py'}]
- `gold_pallets__flask_4992` (flask, gold_pr, expected `None`, verdict=`request_changes`, impact=59): fp=[{'id': 'AR6_bypass:4d46326f191af4bf', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'src/flask/config.py'}, {'id': 'SEC_sast:906febc8697f92a2', 'category': 'SEC_sast', 'severity': 'medium', 'path': 'src/flask/config.py'}, {'id': 'AR3_coupling:a21a1cee69db1ad1', 'category': 'AR3_coupling', 'severity': 'medium', 'path': 'src/flask/config.py'}]
- `gold_pallets__flask_5063` (flask, gold_pr, expected `None`, verdict=`comment`, impact=31): fp=[{'id': 'AR2_layer_violation:f8738f1ce10cc607', 'category': 'AR2_layer_violation', 'severity': 'medium', 'path': 'src/flask/cli.py'}]
- `gold_psf__requests_2317` (requests, gold_pr, expected `None`, verdict=`request_changes`, impact=40): fp=[{'id': 'AR6_bypass:d37919d8bb8b73c8', 'category': 'AR6_bypass', 'severity': 'high', 'path': 'requests/sessions.py'}]

### Verdict Errors
- `ar1_cycle_03_flask` (flask, AR1_cycle, expected_min=`request_changes`, predicted=`approve`, impact=7, tmpl=`None`)
- `ar2_layer_violation_03_flask` (flask, AR2_layer_violation, expected_min=`request_changes`, predicted=`comment`, impact=20, tmpl=`None`)
- `ar2_layer_violation_04_requests` (requests, AR2_layer_violation, expected_min=`request_changes`, predicted=`comment`, impact=20, tmpl=`None`)
- `ar6_bypass_02_flask` (flask, AR6_bypass, expected_min=`request_changes`, predicted=`approve`, impact=0, tmpl=`None`)
- `ar6_bypass_03_flask` (flask, AR6_bypass, expected_min=`request_changes`, predicted=`approve`, impact=0, tmpl=`None`)
- `ctrl_rename_var_02_flask` (flask, ctrl_rename_var, expected_min=`approve_or_comment`, predicted=`block`, impact=37, tmpl=`ctrl_rename_var`)
- `ctrl_rename_var_03_seaborn` (seaborn, ctrl_rename_var, expected_min=`approve_or_comment`, predicted=`block`, impact=56, tmpl=`ctrl_rename_var`)
- `gold_pallets__flask_4992` (flask, gold_pr, expected_min=`approve_or_comment`, predicted=`request_changes`, impact=59, tmpl=`pallets__flask-4992`)
- `gold_psf__requests_2317` (requests, gold_pr, expected_min=`approve_or_comment`, predicted=`request_changes`, impact=40, tmpl=`psf__requests-2317`)

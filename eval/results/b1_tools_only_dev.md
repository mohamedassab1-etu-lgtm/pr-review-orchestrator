# Evaluation Report: `b1_tools_only_dev`

## Headline Metrics
- Examples: 24 (errors: 0)
- Micro P / R / F1: 0.478 / 0.786 / 0.595 (95% CI [0.350, 0.789])
- Macro P / R / F1: 0.933 / 0.806 / 0.836
- FP per negative (>= medium, excl DEBT_untested): 0.500 (95% CI [0.167, 0.818])
- DEBT_untested rate on negatives (reported separately): 1.000
- Hit@3: 0.786
- Verdict accuracy: 0.958 (95% CI [0.875, 1.000])
- Impact-score ROC-AUC: 0.8893
- Grounding rate: None
- Latency p50 / p95: 3.75s / 4.45s
- LLM usage: calls=0, tokens_in=0, tokens_out=0

## Per-Type Breakdown

| Category | TP | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|
| AR1_cycle | 3 | 2 | 0 | 0.600 | 1.000 | 0.750 |
| AR2_layer_violation | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 |
| AR3_coupling | 2 | 0 | 0 | 1.000 | 1.000 | 1.000 |
| AR6_bypass | 1 | 0 | 1 | 1.000 | 0.500 | 0.667 |
| SEC_sast | 2 | 0 | 1 | 1.000 | 0.667 | 0.800 |
| SEC_secret | 1 | 0 | 0 | 1.000 | 1.000 | 1.000 |

## Verdict Confusion Matrix

```json
{
  "approve_or_comment": {
    "approve": 5,
    "comment": 5
  },
  "comment": {
    "comment": 4
  },
  "request_changes": {
    "block": 1,
    "comment": 1,
    "request_changes": 8
  }
}
```

## Error Analysis Dump (FN=3, FP=10)

### False Negatives
- `ar2_layer_violation_03_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation` in `src/flask/templating.py`, tmpl=`None`, verdict=`request_changes`, impact=61): findings=[{'id': 'AR1_cycle:9abf735f81091c29', 'category': 'AR1_cycle', 'severity': 'high', 'path': 'src/flask/templating.py'}, {'id': 'AR4_blast_radius:96b6817b42776a60', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/templating.py'}, {'id': 'DEBT_untested:43a71fd843322a44', 'category': 'DEBT_untested', 'severity': 'low', 'path': 'src/flask/templating.py'}]
- `ar6_bypass_03_flask` (flask, AR6_bypass, expected `AR6_bypass` in `src/flask/wrappers.py`, tmpl=`None`, verdict=`request_changes`, impact=61): findings=[{'id': 'AR1_cycle:fa6fc9c2ff1c8d23', 'category': 'AR1_cycle', 'severity': 'high', 'path': 'src/flask/wrappers.py'}, {'id': 'AR4_blast_radius:bb87f912367fa279', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/wrappers.py'}, {'id': 'DEBT_untested:42e821735df55d0e', 'category': 'DEBT_untested', 'severity': 'low', 'path': 'src/flask/wrappers.py'}]
- `sec_sast_05_flask` (flask, SEC_sast, expected `SEC_sast` in `src/flask/app.py`, tmpl=`ctrl_sast_os_popen`, verdict=`comment`, impact=31): findings=[{'id': 'AR4_blast_radius:339e5c22e9cde49e', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/app.py'}, {'id': 'DEBT_untested:a3c6e4366f079604', 'category': 'DEBT_untested', 'severity': 'low', 'path': 'src/flask/app.py'}]

### False Positives (>= medium, excluding DEBT_untested)
- `ar1_cycle_03_flask` (flask, AR1_cycle, expected `AR1_cycle`, verdict=`request_changes`, impact=61): fp=[{'id': 'AR4_blast_radius:fa732e1307674fca', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/cli.py'}]
- `ar1_cycle_04_flask` (flask, AR1_cycle, expected `AR1_cycle`, verdict=`comment`, impact=44): fp=[{'id': 'AR4_blast_radius:cfb630f366e1da0f', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/blueprints.py'}]
- `ar2_layer_violation_03_flask` (flask, AR2_layer_violation, expected `AR2_layer_violation`, verdict=`request_changes`, impact=61): fp=[{'id': 'AR1_cycle:9abf735f81091c29', 'category': 'AR1_cycle', 'severity': 'high', 'path': 'src/flask/templating.py'}, {'id': 'AR4_blast_radius:96b6817b42776a60', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/templating.py'}]
- `ar6_bypass_03_flask` (flask, AR6_bypass, expected `AR6_bypass`, verdict=`request_changes`, impact=61): fp=[{'id': 'AR1_cycle:fa6fc9c2ff1c8d23', 'category': 'AR1_cycle', 'severity': 'high', 'path': 'src/flask/wrappers.py'}, {'id': 'AR4_blast_radius:bb87f912367fa279', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/wrappers.py'}]
- `ctrl_docstring_02_flask` (flask, ctrl_docstring, expected `None`, verdict=`comment`, impact=31): fp=[{'id': 'AR4_blast_radius:29f2cda8f4aa69ca', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/testing.py'}]
- `ctrl_rename_var_02_flask` (flask, ctrl_rename_var, expected `None`, verdict=`comment`, impact=31): fp=[{'id': 'AR4_blast_radius:874c066f12f88faa', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/ctx.py'}]
- `gold_mwaskom__seaborn_2848` (seaborn, gold_pr, expected `None`, verdict=`comment`, impact=18): fp=[{'id': 'AR4_blast_radius:c0f9e67f4adc7de3', 'category': 'AR4_blast_radius', 'severity': 'medium', 'path': 'seaborn/_oldcore.py'}]
- `gold_pallets__flask_4992` (flask, gold_pr, expected `None`, verdict=`comment`, impact=31): fp=[{'id': 'AR4_blast_radius:4a47d7ce26ee0783', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/config.py'}]
- `gold_pallets__flask_5063` (flask, gold_pr, expected `None`, verdict=`comment`, impact=33): fp=[{'id': 'AR4_blast_radius:fa732e1307674fca', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/cli.py'}]
- `sec_sast_05_flask` (flask, SEC_sast, expected `SEC_sast`, verdict=`comment`, impact=31): fp=[{'id': 'AR4_blast_radius:339e5c22e9cde49e', 'category': 'AR4_blast_radius', 'severity': 'high', 'path': 'src/flask/app.py'}]

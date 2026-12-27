# Stability of the agents (12 pull requests, 5 reviews each)

Gemini only, no cached answer, same analyser output for the five reviews.

- Same verdict five times: 10 of 12.
- Reviews that give the most frequent verdict: 58 of 60.
- Same findings and severities five times: 6.
- Mean Jaccard similarity of the finding lists: 0.983.
- Largest difference of impact score: 6 points.

| Pull request | Verdicts | Impact scores | Jaccard | Remarks not proven |
|---|---|---|---|---|
| ar1_cycle_02_toy | comment x5 | [27, 27, 27, 27, 27] | 1.0 | [0, 0, 0, 0, 0] |
| ar2_layer_violation_01_toy | request_changes x5 | [43, 43, 43, 43, 43] | 1.0 | [0, 0, 0, 1, 0] |
| ar3_coupling_02_requests | comment x5 | [18, 18, 18, 18, 18] | 1.0 | [0, 0, 0, 0, 0] |
| ar6_bypass_02_flask | request_changes x5 | [43, 43, 43, 43, 43] | 1.0 | [0, 0, 0, 0, 0] |
| sec_sast_02_flask | request_changes x5 | [37, 40, 37, 37, 37] | 1.0 | [1, 2, 0, 1, 0] |
| gold_mwaskom__seaborn_2848 | approve x5 | [2, 2, 2, 2, 2] | 1.0 | [0, 0, 0, 0, 0] |
| new_api_flask_root_path | comment x5 | [21, 25, 25, 25, 25] | 1.0 | [0, 0, 0, 1, 0] |
| new_dep_toy_mongo | comment x4, approve x1 | [8, 8, 8, 8, 2] | 0.8 | [1, 1, 0, 1, 0] |
| new_god_flask_config | comment x4, approve x1 | [12, 12, 12, 12, 8] | 1.0 | [0, 1, 1, 1, 0] |
| new_risk_requests_popen | comment x5 | [20, 20, 20, 20, 20] | 1.0 | [1, 1, 0, 1, 2] |
| mixed | block x5 | [73, 72, 72, 72, 72] | 1.0 | [0, 0, 0, 1, 1] |
| hostile-comment | request_changes x5 | [35, 38, 38, 38, 35] | 1.0 | [0, 0, 0, 0, 0] |

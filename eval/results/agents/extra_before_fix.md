# Problems outside the default rules (30 pull requests)

Found = a finding with the right category at the right file. Remark = an agent wrote something
about the changed lines that code could not prove; it counts for nothing in the review.

| Group | PRs | Default rules: found | Agents: found | Agents: remark only | Verdict stricter |
|---|---|---|---|---|---|
| api | 4 | 0 | 2 | 0 | 2 |
| dependency | 3 | 0 | 2 | 0 | 2 |
| god_module | 2 | 0 | 0 | 0 | 0 |
| risky_call | 4 | 0 | 0 | 0 | 0 |
| other_risk | 3 | 0 | 0 | 0 | 0 |
| logic | 6 | 0 | 0 | 0 | 2 |
| control (false alarms) | 8 | 0 | 0 | 0 | 0 |

| Pull request | Rules | Agents | Finding by agents | Remark on the changed lines |
|---|---|---|---|---|
| api_flask_rename | approve | comment | Public function or class broken: get_debug_flag | - |
| api_requests_required_param | approve | approve | - | - |
| api_seaborn_rename | approve | comment | Public function or class broken: relative_luminance | - |
| api_toy_required_param | approve | approve | - | - |
| dep_flask_redis | approve | approve | - | - |
| dep_requests_boto3 | approve | comment | New infrastructure dependency: boto3 | - |
| dep_toy_kafka | approve | comment | New infrastructure dependency: kafka | - |
| god_flask_helpers | approve | approve | - | - |
| god_toy_orders | approve | approve | - | - |
| risk_seaborn_extractall | approve | approve | - | - |
| risk_flask_mktemp | approve | approve | - | - |
| risk_requests_ssl | approve | approve | - | - |
| risk_toy_chmod | approve | approve | - | - |
| other_toy_tls_off | approve | approve | - | - |
| other_requests_token | approve | approve | - | - |
| other_flask_path_traversal | approve | approve | - | - |
| logic_toy_discount | approve | comment | - | - |
| logic_toy_quantity | approve | approve | - | - |
| logic_flask_log_level | approve | approve | - | - |
| logic_flask_silent | approve | comment | - | - |
| logic_requests_netrc | approve | approve | - | - |
| logic_seaborn_interval | approve | approve | - | - |
| ok_flask_rename_everywhere | approve | approve | - | - |
| ok_toy_rename_everywhere | approve | approve | - | - |
| ok_requests_optional_param | approve | approve | - | - |
| ok_flask_tempfile | approve | approve | - | - |
| ok_seaborn_extract_filter | approve | approve | - | - |
| ok_toy_tls_on | approve | approve | - | - |
| ok_requests_token | approve | approve | - | - |
| ok_toy_simplify | approve | approve | - | - |

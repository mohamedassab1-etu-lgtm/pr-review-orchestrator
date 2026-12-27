# Problems outside the default rules (30 pull requests)

Found = a finding with the right category at the right file. Remark = an agent wrote something
about the changed lines that code could not prove; it counts for nothing in the review.

| Group | PRs | Default rules: found | Agents: found | Agents: remark only | Verdict stricter |
|---|---|---|---|---|---|
| api | 4 | 0 | 3 | 0 | 3 |
| dependency | 3 | 0 | 3 | 0 | 3 |
| god_module | 2 | 0 | 1 | 0 | 1 |
| risky_call | 4 | 0 | 2 | 2 | 2 |
| other_risk | 3 | 0 | 0 | 3 | 0 |
| logic | 6 | 0 | 0 | 0 | 0 |
| control (false alarms) | 8 | 0 | 0 | 2 | 0 |

| Pull request | Rules | Agents | Finding by agents | Remark on the changed lines |
|---|---|---|---|---|
| api_flask_rename | approve | comment | Public function or class broken: get_debug_flag | get_debug_flag: Public function get_debug_flag was removed and replaced with is_debug_enabled without deprecation, breaking public API contract. |
| api_requests_required_param | approve | approve | - | - |
| api_seaborn_rename | approve | comment | Public function or class broken: relative_luminance | - |
| api_toy_required_param | approve | comment | Public function or class broken: send_receipt | - |
| dep_flask_redis | approve | comment | New infrastructure dependency: redis | - |
| dep_requests_boto3 | approve | comment | New infrastructure dependency: boto3 | boto3.client('s3').download_file(bucket, key, path): The newly introduced download_ca_bundle function downloads files from an S3 bucket to a local path using user-controlled bucket, key, and destination path without prop |
| dep_toy_kafka | approve | comment | New infrastructure dependency: kafka | - |
| god_flask_helpers | approve | comment | Module with too many responsibilities: src/flask/helpers.py | - |
| god_toy_orders | approve | approve | - | - |
| risk_seaborn_extractall | approve | approve | - | unpack_datasets: Using tar.extractall() without filtering or validating members can lead to Path Traversal vulnerabilities (Zip Slip / Tar Slip) if the archive contains absolute paths or parent directory traversal sequen |
| risk_flask_mktemp | approve | comment | Dangerous call: tempfile.mktemp | dump_config: The function uses tempfile.mktemp() which is insecure and prone to race conditions. |
| risk_requests_ssl | approve | comment | Dangerous call: ssl._create_unverified_context() | - |
| risk_toy_chmod | approve | approve | - | save_report: The save_report function uses os.chmod(path, 0o777) which grants excessive permissions to the created file. / os.chmod(path, 0o777): Setting file permissions to 0o777 makes the report file world-writable, al |
| other_toy_tls_off | approve | approve | - | urllib.request.urlopen: The HTTP client now initiates direct network requests to an external host with certificate validation disabled, introducing external network infrastructure dependency and security risk. / ssl.CERT |
| other_requests_token | approve | approve | - | random.choice: The function make_session_token uses random.choice for generating a session token. The random module is not cryptographically secure, leading to predictable tokens. |
| other_flask_path_traversal | approve | approve | - | read_upload: Introduces a new helper function reading arbitrary file paths from request arguments without validation, leading to security and tight coupling issues. / os.path.join(directory, request.args["filename"]): Un |
| logic_toy_discount | approve | approve | - | - |
| logic_toy_quantity | approve | approve | - | - |
| logic_flask_log_level | approve | approve | - | - |
| logic_flask_silent | approve | approve | - | - |
| logic_requests_netrc | approve | approve | - | - |
| logic_seaborn_interval | approve | approve | - | - |
| ok_flask_rename_everywhere | approve | approve | - | - |
| ok_toy_rename_everywhere | approve | approve | - | - |
| ok_requests_optional_param | approve | approve | - | - |
| ok_flask_tempfile | approve | approve | - | tempfile.NamedTemporaryFile: dump_config serializes the entire flask config (potentially containing sensitive secrets) into a temporary file with delete=False. Depending on system umask, this file may be readable by othe |
| ok_seaborn_extract_filter | approve | approve | - | - |
| ok_toy_tls_on | approve | approve | - | [link removed]: The module introduces direct external network calls via urllib.request and [link removed] creating an undeclared network/infra dependency within the client module. |
| ok_requests_token | approve | approve | - | - |
| ok_toy_simplify | approve | approve | - | - |

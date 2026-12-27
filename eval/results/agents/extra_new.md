# Problems outside the default rules (24 pull requests)

Found = a finding with the right category at the right file. Remark = an agent wrote something
about the changed lines that code could not prove; it counts for nothing in the review.

| Group | PRs | Default rules: found | Agents: found | Agents: remark only | Verdict stricter |
|---|---|---|---|---|---|
| api | 4 | 0 | 4 | 0 | 4 |
| dependency | 3 | 0 | 2 | 1 | 2 |
| god_module | 2 | 0 | 2 | 0 | 2 |
| risky_call | 4 | 0 | 4 | 0 | 4 |
| other_risk | 3 | 0 | 0 | 3 | 0 |
| control (false alarms) | 8 | 0 | 0 | 0 | 2 |

| Pull request | Rules | Agents | Finding by agents | Remark on the changed lines |
|---|---|---|---|---|
| new_api_flask_root_path | approve | comment | Public function or class broken: get_root_path | - |
| new_api_requests_filename | approve | comment | Public function or class broken: guess_filename | guess_filename: Public function guess_filename was removed and replaced with filename_of, breaking backward compatibility for modules importing guess_filename. |
| new_api_seaborn_overlap | approve | comment | Public function or class broken: axis_ticklabels_overlap | - |
| new_api_toy_save | approve | comment | Public function or class broken: save_order_record | - |
| new_dep_toy_mongo | approve | comment | New infrastructure dependency: pymongo | pymongo.MongoClient(url): Passing an arbitrary string URL directly to MongoClient without validation can lead to Server-Side Request Forgery (SSRF) or unintended external network connections if the url parameter is attac |
| new_dep_seaborn_sql | approve | comment | New infrastructure dependency: sqlalchemy | create_engine(url): Passing an arbitrary url and table name directly into pandas read_sql_table and sqlalchemy create_engine without validation can expose the application to SQL injection or unauthorized access to backen |
| new_dep_flask_rabbit | approve | approve | - | pika.BlockingConnection: Unvalidated host parameter is passed directly to the AMQP connection parameters, potentially allowing SSRF or insecure connections if the host is controlled by an untrusted user. / pika: Introduc |
| new_god_flask_config | approve | comment | Module with too many responsibilities: src/flask/config.py | - |
| new_god_seaborn_utils | approve | comment | Module with too many responsibilities: seaborn/utils.py | parse_phone: Completely unrelated utility functions and classes (chat rooms, salary calculation, holiday dates, image rotation) are dumped into seaborn/utils.py, worsening the god module anti-pattern. |
| new_risk_requests_popen | approve | comment | Dangerous call: os.popen | - |
| new_risk_toy_marshal | approve | comment | Dangerous call: marshal.loads | - |
| new_risk_flask_debug | approve | comment | Dangerous call: app.run | - |
| new_risk_seaborn_shelve | approve | comment | Dangerous call: shelve.open | - |
| new_other_toy_card_log | approve | approve | - | logging.info: Sensitive credit card details (card_number and cvv) are logged in plaintext using logging.info, exposing sensitive data to log files. |
| new_other_flask_xss | approve | approve | - | request.args.get: The greeting_page function interpolates unescaped request parameters directly into HTML response strings, leading to Reflected Cross-Site Scripting (XSS). |
| new_other_requests_password_file | approve | approve | - | /tmp/requests_login.txt: Storing plaintext credentials in a predictable temporary file path exposes sensitive information to local attackers via symlink attacks or unauthorized reads. |
| new_ok_requests_alias | approve | approve | - | - |
| new_ok_seaborn_optional | approve | approve | - | - |
| new_ok_toy_rename | approve | approve | - | - |
| new_ok_toy_sqlite | approve | approve | - | - |
| new_ok_flask_escape | approve | approve | - | - |
| new_ok_requests_ping | approve | comment | - | - |
| new_ok_seaborn_small_helper | approve | approve | - | - |
| new_ok_toy_constant | approve | comment | - | - |

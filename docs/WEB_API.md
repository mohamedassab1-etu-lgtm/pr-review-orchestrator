# Web API (Phase 7a backend, as observed for the 7b frontend)

These payloads were captured with `curl` from a running `prreview serve` on 2026-12-11.
Absolute paths are replaced by `<workdir>` / `<repo>`; tokens are never shown.

## Rules for every call

- The server binds to `127.0.0.1:8765` only. `Host` must be exactly `127.0.0.1:8765` or
  `localhost:8765`; a `POST` with a foreign `Origin` is refused (403).
- Every `/api/*` call needs the header `X-Prreview-Token: <token>`. Without it: `401
  {"detail": "Missing or invalid X-Prreview-Token"}`. The token is printed by `prreview serve` in the
  launch URL (`/?token=...`). The frontend reads it once, keeps it in `sessionStorage` and removes it
  from the address bar.
- Every response carries `Content-Security-Policy: default-src 'self'; script-src 'self';
  style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; object-src 'none'`,
  `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`; API responses add
  `Cache-Control: no-store`.
- Errors are always `{"detail": "<one line>"}` with status 400, 401, 403, 404, 409 or 413.

## Pages and assets

| Method | Path | Returns |
| --- | --- | --- |
| GET | `/` | `static/index.html` |
| GET | `/static/{path}` | a file under `src/prreview/web/static/` (path-checked) |

## System

`GET /api/status` (`?refresh=true` skips the 5 s cache)

```json
{"version": "0.1.0", "sandbox_mode": "docker",
 "docker": {"status": "amber", "reachable": true, "version": "29.10.1",
            "image": "prreview-sandbox:latest", "image_present": false,
            "detail": "Docker 29.10.1 reachable; sandbox image 'prreview-sandbox:latest' missing"},
 "ollama": {"status": "green", "reachable": true, "base_url": "http://localhost:11434",
            "configured_small": "qwen2.5-coder:7b", "configured_large": "qwen2.5-coder:7b",
            "available_models": ["qwen2.5-coder:7b"], "loaded_models": [],
            "detail": "Ollama reachable (model idle/unloaded)"},
 "memory": {"status": "green", "available_mb": 8875, "total_mb": 9947, "min_required_mb": 3072},
 "git": {"commit": "6d046b2...", "dev_freeze_tag": true, "test_results_final_tag": true},
 "github_token_configured": false, "checked_at": 1797031940.23}
```

`status` values are `green`, `amber`, `red`.

`GET /api/about`: `name`, `language_scope`, `orchestration` (one line), `invariants` (7 strings),
`deferred` (list of strings).

## Choosing a PR

`GET /api/scenarios`

```json
{"toy": {"available": true, "repo": "<workdir>/demo/toy/repo", "main_sha": "7dff276f...",
         "scenarios": [{"id": "regress/ar1-cycle", "branch": "regress/ar1-cycle",
                        "repo": "<workdir>/demo/toy/repo", "base_sha": "7dff276f...",
                        "head_sha": "bf9b74ff...", "arch_config": "<workdir>/demo/toy/repo/architecture.yaml",
                        "expected_category": "AR1_cycle", "expected_verdict": "comment",
                        "changed_file": "src/myapp/services/orders.py",
                        "deferred_in_mvp": false, "available": true}]},
 "manifest": [{"id": "ar1_cycle_01_toy", "kind": "AR1_cycle", "split": "test", "host": "toy",
               "repo": "<repo>/data/repos/toy_host/repo", "base_sha": "...", "head_sha": "...",
               "arch_config": "<repo>/eval/datasets/arch/toy.yaml",
               "label_summary": {"category": "AR1_cycle", "file": "src/myapp/services/orders.py",
                                 "expected_min_verdict": "comment", "cwe": null},
               "available": true}]}
```

There are 13 toy scenarios (4 harmless, 9 regressions; `ar5` and `ar7` have `deferred_in_mvp: true`)
and 48 manifest entries. Since Phase 7c the payload also has a `demo` key with the same shape as `toy`,
plus `name`, `title`, `story`, `note` and `experimental` per scenario. It lists the seven `demo/*`
branches once `prreview demo prepare` has built the demo repo (it is never built by the API), and
`{"available": false, "message": ...}` before that.

`GET /api/replays` lists the folders of `demo/replays/` (written by `prreview demo prepare`: seven demo
scenarios in full mode and three tools-only benchmark examples). `meta.json` holds `title`, `story`,
`source` (`demo` or `benchmark`), `expected_verdict`, `mode`, `options`, `seconds`, `llm_calls`. One
entry has `name`, `meta`, `verdict`, `impact_score`, `findings_count`, `has_trace`.
`GET /api/replays/{name}` returns `{"name", "meta", "final", "trace": [<trace line>, ...]}`.

## Runs

`POST /api/runs` (JSON body; unknown keys are refused)

```json
{"repo": "<workdir>/demo/toy/repo", "base": "7dff276f...", "head": "bf9b74ff...",
 "options": {"llm": false, "explain": false, "triage": false, "verify": true,
             "synthesize": false, "mode": "none", "config": "<arch_config>", "cleanup": true}}
```

`base`/`head` are 7 to 40 hex characters. `mode` is `docker`, `none` or `null` (server default).
Instead of `repo`/`base`/`head`, a read-only `github_url` may be given. Answers the run metadata
(below). 409 when a run is already in flight or when memory is too low for an LLM or Docker run.

`GET /api/runs` returns `{"runs": [<meta>, ...]}`, newest first.

`GET /api/runs/{run_id}` returns the run metadata plus `final` once done:

```json
{"run_id": "0a73e85133b34db2", "status": "done", "created_at": "...", "started_at": "...",
 "finished_at": "...", "exit_code": 0, "error": null, "params": {"repo": "...", "base": "...",
 "head": "...", "options": {"...": "..."}, "config_resolved": "..."},
 "verdict": "comment", "impact_score": 27, "findings_count": 2, "has_report": true,
 "trace_events_count": 9,
 "final": {"verdict": "comment", "impact_score": 27, "summary": "...",
           "findings": [{"id": "AR1_cycle:e20a4982ad6d1cf0", "agent": "dependency",
                         "category": "AR1_cycle", "title": "New dependency cycle involving ...",
                         "severity": "medium", "confidence": 0.95,
                         "location": {"path": "src/myapp/services/orders.py", "start_line": 7, "end_line": 7},
                         "evidence": [{"tool": "networkx", "kind": "cycle",
                                       "data": {"added_edges": [["myapp.services.orders", "myapp.services.notifications"]],
                                                "cycle_nodes": ["..."], "cycle_path": ["...", "...", "..."]}},
                                      {"tool": "verifier", "kind": "recheck",
                                       "data": {"status": "confirmed", "tool": "ast",
                                                "previous_severity": "medium", "detail": "..."}}],
                         "explanation": "...", "suggestion": null, "introduced_by_pr": true}],
           "analysts": {"debt": "ok", "dependency": "ok", "security": "ok"},
           "cost": {"tokens_in": 0.0, "tokens_out": 0.0, "llm_calls": 0.0, "verified_confirmed": 1.0,
                    "verified_downgraded": 0.0, "verified_dropped": 0.0, "seconds": 4.93, "usd": 0.0},
           "notices": ["NOT SANDBOXED: analysers ran in-process without Docker isolation (SANDBOX_MODE=none).",
                       "Verifier checked 1 finding(s): 1 confirmed, 0 downgraded, 0 dropped."]}}
```

`status` is one of `queued`, `running`, `done`, `failed`, `cancelled`.

Evidence kinds the UI knows how to show: `cycle` (`added_edges`, `cycle_nodes`, `cycle_path`),
`layer_violation` (`edge`, `layers`, `forbidden_reasons`), `layer_bypass` (`edge`, `layers`,
`layer_gap`, `skipped_layers`), `metric_delta` from networkx (AR3: `module`, `reasons`, `new_fanout`,
`new_fanin`, `instability_delta`; AR4: `changed_modules`, `dependents_count`, `total_modules`,
`blast_ratio`, `base_p90`), `rule_match` (Semgrep `rule_id`, `cwe`, `message`, lines),
`secret_match` (`pattern`, `redacted`), `tests_touched`, `recheck` (verifier), `triage_verdict`
(LLM: `verdict`, `previous_severity`), `cluster` (`members`). Anything else is shown as raw JSON.

`GET /api/runs/{run_id}/report.md` returns the Markdown report (`text/markdown`).

`POST /api/runs/{run_id}/cancel` returns the updated metadata.

`GET /api/runs/{run_id}/events` is a Server-Sent Events stream:

```text
event: stage
data: {"ts": "...", "run_id": "ea78a0c26dc7", "node": "ingest", "status": "ok", "seconds": 0.10,
       "tokens_in": 0, "tokens_out": 0, "error": null}

event: status
data: {"run_id": "0a73e85133b34db2", "status": "done", "error": null}

event: done
data: {<run metadata without final>}

event: heartbeat
data: {"ts": "..."}
```

A `stage` event arrives when a node FINISHES (there is no "started" event), in the order ingest,
plan, debt / dependency / security (any order), join, enrich, verify, synthesize. A skipped analyst
is written to the trace with `status: "ok"`; the `skipped` flag lives only in the agent report, not
in the trace, so the UI cannot show "skipped" for a live run. Because `EventSource` cannot send the token header, the frontend
reads this stream with `fetch()` and parses the `event:` / `data:` lines itself.

## Evaluation

| Path | Main keys |
| --- | --- |
| `GET /api/eval/summary` | `test_available`, `dev_available`, `test_summaries` and `dev_summaries` (by run id such as `b3_full_test`), `paired`, `dev_vs_test`, `ledger`, `stress_overall` |
| `GET /api/eval/final` | `summaries`, `paired`, `dev_vs_test`, `markdown`, `ledger` |
| `GET /api/eval/runs` | `runs: [{run_id, split, config_name, summary}]`, `ledger` |
| `GET /api/eval/runs/{id}` | `config_meta`, `cache_note`, `summary`, `errors` (`false_negatives`, `false_positives`, `verdict_errors`), `markdown` |
| `GET /api/eval/stress` | `overall`, `by_tamper_type`, `cases`, `markdown` |
| `GET /api/eval/manifest` | `?kind=&split=&host=&page=&page_size=` (max 100): `total`, `filtered`, `facets`, `items` |

One summary (`b3_full_test`), shortened:

```json
{"n_examples": 24, "n_errors": 0,
 "per_category": {"AR1_cycle": {"tp": 3.0, "fp": 0.0, "fn": 0.0, "precision": 1.0, "recall": 1.0, "f1": 1.0}},
 "other": {"tp": 0.0, "fp": 1.0, "fn": 0.0, "by_category": {"AR4_blast_radius": 1}},
 "micro": {"precision": 0.9333, "recall": 1.0, "f1": 0.9655},
 "macro": {"precision": 1.0, "recall": 1.0, "f1": 1.0},
 "fp_per_negative": 0.1, "verdict_accuracy": 1.0, "impact_score_auc": 0.9929,
 "cost_latency": {"latency_p50_s": 3.37, "latency_p95_s": 4.63, "tokens_in": 0.0, "tokens_out": 0.0, "llm_calls": 0.0},
 "bootstrap_95ci": {"micro_f1": [0.9655, 0.8799, 1.0], "fp_per_negative": [0.1, 0.0, 0.3002],
                    "verdict_accuracy": [1.0, 1.0, 1.0]},
 "cache_note": "LLM cache hit: b3_full_test reused cached LLM answers from an earlier run ..."}
```

Interval triples are `[point, low, high]`. `paired` keys look like
`b3_full_test_minus_b0_diff_llm_test` with `micro_f1_diff`, `paired_correct_diff`, `fp_per_neg_diff`,
`verdict_acc_diff`, each `[point, low, high]`.

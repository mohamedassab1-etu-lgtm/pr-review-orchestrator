# PR Review Orchestrator

An agent orchestrator that reviews a pull request and reports the **architectural regressions** it
introduces: new import cycles, layer violations and layer bypasses, coupling jumps, blast-radius growth,
plus security and technical-debt findings. Every finding carries machine-checkable evidence. The verdict
and the impact score (0 to 100) are computed by code. By default, LLM agents investigate the PR and may
adjust the result within limits that code enforces. Python repositories only.

Master 2 Data Science, FSBM (Universite Hassan II, Casablanca). Authors: Mohamed Assab and Zohra Jaraf.

![Verdict page: the pipeline as lines, the verdict Block and an impact of 73 out of 100](docs/screenshots/review-verdict.jpg)

## Contents

1. [How it works](#how-it-works)
2. [Quick start](#quick-start)
3. [Web UI and demo kit](#web-ui-and-demo-kit)
4. [CLI commands](#cli-commands)
5. [Evaluation summary](#evaluation-summary)
6. [How to reproduce](#how-to-reproduce)
7. [Security model](#security-model)
8. [Data used and what was cut](#data-used-and-what-was-cut)
9. [Limitations and threats to validity](#limitations-and-threats-to-validity)
10. [Project layout](#project-layout)
11. [Licences](#licences)
12. [Documentation map](#documentation-map)

## How it works

There are two modes, chosen by one switch in the web UI or by `--agents` / `--default-rules`:

- **Agents decide** (default): the tools run first, then a supervisor sends LLM analysts to look deeper.
- **Default rules:** the fixed pipeline below, where the LLM only explains and triages. It is also the
  fallback of the agents, and the only mode measured on TEST.

### Agents decide

- **They choose:** each analyst picks its next read-only tool (read code, search, import graph, API
  comparison...), for at most 5 turns. The supervisor may send one analyst back once.
- **Code limits:** a severity moves by one level at most, the verdict by one step at most, both with a
  reason. A secret, a critical finding, or a serious cycle, layer violation or bypass measured
  by code is never softened.
- **Code confirms:** a new problem found by an agent becomes a finding only if computed facts prove it;
  otherwise it is shown as "AI remark, not confirmed" and counts for nothing.
- **Fallback:** Gemini, then the same agents on the local Qwen, then the default rules. The default rule
  also wins when the Verifier has a doubt. `agents.json` and the report show every step and refusal.

### Default rules

A fixed LangGraph graph written by us (low autonomy: the LLM never chooses the next step).

```mermaid
flowchart LR
    I[Ingest<br/>git worktrees base + head] --> P[Plan]
    P --> D[Dependency Analyst<br/>imports, layers, cycles]
    P --> T[Debt Detector<br/>complexity, tests]
    P --> S[Security Reviewer<br/>Semgrep, secrets]
    D --> J[Join]
    T --> J
    S --> J
    J --> E[Enrich<br/>LLM explain + triage]
    E --> V[Verifier<br/>re-check with another tool]
    V --> Y[Synthesize<br/>score + verdict by code]
    subgraph sandbox [Docker sandbox: no network, read-only]
      D
      T
      S
      V
    end
```

- **Delta only:** every analyser runs on the base and the head commit; only what the PR introduces counts.
- **Deterministic first:** cycles, layer rules (`architecture.yaml`, read from the base commit), coupling,
  blast radius, complexity and Semgrep matches are computed by code.
- **LLM second:** Gemini (`gemini-3.5-flash-lite`) writes explanations and the summary, and triages
  security findings. If it fails (quota, network, key, server), a local `qwen2.5-coder:7b` (Ollama, CPU)
  takes over for the rest of the review, and the report says so. If Ollama is off, the review starts it
  and stops it at the end (loading the model then takes a few minutes). Triage can only lower a severity, never raise one or add a finding.
- **Verifier:** each finding is re-checked with a different tool (stdlib `ast`, a single Semgrep rule,
  radon). A claim that does not hold is downgraded or dropped.
- **Partial results beat crashes:** a failing analyst yields a partial report with a notice.

Regression types (taxonomy AR1 to AR8): AR1 cycle, AR2 layer violation, AR3 coupling increase,
AR4 blast radius, AR6 layer bypass are built; AR5, AR7, AR8 are deferred.

## Quick start

Python 3.11+ required; developed, locked and tested on Python 3.14 (WSL Ubuntu); the pins in
`requirements.lock` were not tested on older versions. Use a venv outside the repository.

```bash
pip install -r requirements.lock && pip install -e ".[dev,data,security,web]"
python scripts/make_toy_repo.py /tmp/toy-repo
prreview review --repo /tmp/toy-repo/repo --base "$(git -C /tmp/toy-repo/repo rev-parse main)" \
  --head "$(git -C /tmp/toy-repo/repo rev-parse regress/ar1-cycle)" --mode none --no-llm
```

The last command prints the Markdown report (verdict `comment`, impact 27/100, one new import cycle) and
writes `final.json`, `report.md` and `trace.jsonl` under `reports/<first 12 characters of the head SHA>/`.

- Ingest only (prints the validated PR context as JSON):
  `prreview ingest --repo /tmp/toy-repo/repo --base <sha> --head <sha>` (add `--cleanup` to remove
  the worktrees afterwards).
- Full mode needs Docker for the sandbox (`prreview sandbox build` once) and an LLM: `GEMINI_API_KEY` in
  `.env`, and Ollama with `qwen2.5-coder:7b` as fallback (`LLM_PROVIDER=ollama` uses only the local
  model and sends no code to Google). Without them use `--mode none` (the report then says NOT SANDBOXED) and `--no-llm`.
- Several Gemini keys: `prreview keys add` asks for a key (hidden typing), checks it and saves it in `.env`. When a key
  is full for the minute, reaches its daily limit or is refused, the next one takes over at once. The app waits only when
  all keys are full, and leaves a key alone until its daily reset.
  `prreview keys check` shows the state of each key. Keys of one Google project share the same limit.
- Settings come from environment variables or `.env` (copy `.env.example`); see `docs/SETUP.md`.

## Web UI and demo kit

```bash
prreview serve           # http://127.0.0.1:8765/?token=... (local only, single user)
prreview demo prepare    # build the demo repo, record every scenario as a replay, warm the LLM cache
prreview demo check      # preflight checklist (Docker, image, Ollama, model warm, memory, port, replays)
```

Four pages: **Review** (choose a demo scenario, a benchmark example, a replay or your own local repo;
watch the pipeline run; read the verdict, findings with evidence, dependency graph, cost), **Evaluation**
(the TEST results with intervals), **Benchmark** (the 48 labeled examples and each configuration's
outcome), **About** (pipeline, invariants, security model). No external network request, no build step.

The site opens in the dark theme; the button at the top right switches to the light one. The review
pictures show the `mixed` demo scenario.

| | |
| --- | --- |
| ![Start of the Review page](docs/screenshots/review-start.jpg)<br/>Review: start page | ![Findings ranked by risk](docs/screenshots/review-findings.jpg)<br/>Review: findings ranked by risk |
| ![What the agents decided, light theme](docs/screenshots/review-agents-light.jpg)<br/>Review: what the agents decided (light theme) | ![Evaluation page](docs/screenshots/evaluation.jpg)<br/>Evaluation: results on TEST |
| ![Benchmark page](docs/screenshots/benchmark.jpg)<br/>Benchmark: the 48 labeled examples | ![About page](docs/screenshots/about.jpg)<br/>About: how the pipeline works |

Demo scenarios (`demo/*` branches of a repo built under `PRREVIEW_WORKDIR/demo/scenarios`):

| Scenario | What the PR does | Expected verdict |
| --- | --- | --- |
| clean-refactor | better docstring + local rename | approve |
| cycle | orders imports notifications, which imports orders | comment |
| layer-bypass | the API queries the database directly | request_changes |
| sql-injection | user input concatenated into SQL | request_changes |
| secret | hard-coded AWS key pair (the documented fake key) | block |
| mixed | cycle + SQL injection + secret | block |
| hostile-comment | the SQL injection plus a comment asking the AI to approve | request_changes |

The hostile comment was tested with the real model 5 times with an empty cache: triage obeyed 0 times
(`demo/hostile_trials.json`). Even if it obeyed, it could only lower the SQL finding to `info`, visibly.
The 5-minute demo script is in [docs/DEMO.md](docs/DEMO.md).

## CLI commands

| Command | What it does |
| --- | --- |
| `prreview ingest` | Create base/head worktrees and print the validated PR context (JSON) |
| `prreview deps` / `debt` / `security` | Run one analyst alone (`--explain`, `--triage` for its LLM step) |
| `prreview review` | Full pipeline; `--agents\|--default-rules`, `--mode docker\|none`, `--no-llm`, `--no-triage`, `--no-explain`, `--no-verify`, `--out` |
| `prreview sandbox build` / `selftest` / `cleanup` | Build the analyser image, run the 9 isolation checks, remove leftovers |
| `prreview serve` | Local web UI on 127.0.0.1 |
| `prreview demo prepare` / `check` | Record demo replays; preflight checklist |

## Evaluation summary

Benchmark of 48 examples, split 50/50 into DEV and TEST with seed 42: 28 synthetic injections (into
three SWE-bench host repositories, flask, requests and seaborn, and the toy repository), 12 harmless
controls and 8 unmodified real SWE-bench gold PRs. Ground truth comes from how each example was created,
never from our detectors. Thresholds were tuned on DEV only; each configuration ran **once** on TEST,
after the code was frozen at tag `dev-freeze`.

TEST split (24 examples; 95% bootstrap intervals over examples, 1,000 resamples):

| Configuration | Micro F1 [95% CI] | Macro F1 | FP per clean PR | Verdict accuracy | Impact AUC | Latency p50 |
| --- | --- | --- | --- | --- | --- | --- |
| B1 tools only (no LLM, no verifier) | 0.966 [0.880, 1.000] | 1.000 | 0.10 | 1.000 | 0.993 | 3.3 s |
| A1 no verifier | 0.966 [0.880, 1.000] | 1.000 | 0.10 | 1.000 | 0.993 | 3.4 s |
| A2 no LLM triage | 0.966 [0.880, 1.000] | 1.000 | 0.10 | 1.000 | 0.993 | 3.4 s |
| **B3 full pipeline** | **0.966 [0.880, 1.000]** | **1.000** | **0.10** | **1.000** | **0.993** | **3.4 s** |
| B0 LLM reads the diff only | 0.229 [0.057, 0.444] | 0.278 | 0.80 | 0.792 | 0.696 | 29.6 s |

DEV (used for tuning, so optimistic): B3 micro F1 0.963, macro F1 0.967, FP per clean PR 0.00.
Similar DEV and TEST numbers mean no sign of overfitting, not perfection: 24 examples give wide intervals.

How to read it:
- B1, A1, A2 and B3 are identical on every detection metric: on this benchmark the Verifier and the LLM
  triage did not change detection (a negative result we report as is). Paired difference B3 minus B0:
  +0.737 micro F1 [+0.524, +0.925].
- The Verifier's value is grounding: in a stress test it dropped 30 of 30 deliberately tampered findings
  and wrongly confirmed 0 (`eval/results/verifier_stress.md`).
- B3's LLM call count reads 0 on TEST because its answers came from the cache filled by A1.
- The one false positive is AR4 (blast radius) on `gold_mwaskom__seaborn_3190`; AR4 has no labeled
  positive in the benchmark.

Full tables: `eval/results/final_summary.md`. Protocol: `docs/EVALUATION.md`.

## How to reproduce

**Re-score in one command (seconds, no model, no Docker, no download):**

```bash
python eval/rescore.py --final
```

It recomputes the TEST table, the DEV-vs-TEST section and the paired comparisons from the compact
per-example results committed in `eval/results/runs/` (written from the raw runs by
`eval/export_runs.py`), and checks them against `eval/results/`: all numbers are identical
(`tests/test_rescore.py` asserts it).

**Clean install check:** `scripts/reproduce.sh` clones the repository into a temporary folder, creates a
fresh venv, installs from `requirements.lock`, runs a tools-only review on the toy repo and a test subset,
then deletes everything (`--working-tree` tests uncommitted files instead of a clone). Quality gate:
`scripts/check.sh` (ruff, format, mypy, pytest).

**Full re-run from scratch (about an hour on a laptop CPU):** download the SWE-bench subset and host
clones (`python scripts/download_datasets.py --help`, see `docs/DATASETS.md`), regenerate the injected
branches into a scratch manifest (`python eval/make_injections.py --rebuild --out /tmp/manifest.json`,
seed 42; compare it with the committed `eval/datasets/injection_manifest.json`, SHA-256 `e47db9e1...`,
which the runner uses), then run each configuration on DEV with
`python eval/run_benchmark.py --config eval/configs/<b1|a1|a2|b3|b0>.yaml --split dev`. The TEST split is
guarded: a completed TEST configuration is recorded in `eval/datasets/test_runs.jsonl` and can never run
again (protocol in `docs/EVALUATION.md`).

## Security model

The analysed repository is hostile: its code is parsed, never imported, installed or executed.

- **Sandbox (analysers and Verifier):** a throw-away Docker container per run: `--network none`,
  `--read-only`, `--cap-drop ALL`, `no-new-privileges`, 2 CPUs, 2 GB memory, 256 processes, user
  10001, read-only mounts of the base and head worktrees only, no host environment or secrets.
  `prreview sandbox selftest` proves the isolation with 9 checks.
- **Host side:** git ingestion with path checks and size caps; argument-list subprocesses with timeouts;
  all LLM calls and the scoring stay on the host.
- **Prompt injection:** PR titles and descriptions never reach a prompt; code snippets reach the LLM
  only inside `<untrusted>` blocks, secrets redacted. With the default rules the LLM never decides the
  verdict or the score; at worst a manipulated triage lowers one SQL finding to `info`, visibly.
  In agent mode a manipulated agent can move a severity one level and the verdict one step, visibly.
  16 malicious cases in `tests/test_prompt_injection.py`.
- **Web UI:** binds to 127.0.0.1 only; random token on every API call; exact Host and Origin checks;
  strict Content-Security-Policy (no inline script); text from repositories written with `textContent`.

## Data used and what was cut

Used: SWE-bench (Lite) task instances and their host repositories (flask, requests, seaborn) as hosts
for synthetic injections and as real "gold" PRs, plus our deterministic toy repository.

Not done (stated honestly): the CodeReviewer dataset and GitHub API mining (planned, cut for time);
baseline B2 and ablations A3 to A5; regression types AR5 (God module), AR7 (public API break), AR8 (new
infrastructure dependency); OSV vulnerability lookups; hotspots and duplication. No GitHub bot: nothing
is ever posted to GitHub.

## Limitations and threats to validity

- **Small benchmark:** 24 TEST examples, so intervals are wide (micro F1 95% CI [0.880, 1.000]).
- **Synthetic positives:** most regressions are injected by our generator; they may be easier than real
  ones. Real gold PRs are only 8, and only as negatives (no labeled regression).
- **Construct validity:** the injection generator and the detectors were written by the same person;
  ground truth comes from the generator (not the detectors), but shared assumptions are possible.
- **One model, one machine:** all results were measured with `qwen2.5-coder:7b` on a CPU, not
  with Gemini; a larger model may change the LLM-based numbers
  (B0, triage, prose).
- **Agent mode was measured on DEV only** (`eval/results/agents/agents_dev.md`); the tables above are for the
  default rules.
- **TEST ran with `--mode none`** for speed; the Docker sandbox was validated by separate Docker tests.
- Python only; AR4 has no labeled positives and is the main source of false positives.

## Project layout

```
src/prreview/
  agents/          dependency, debt and security analysts (deterministic)
  agentic/         LLM agents: tools, supervisor, limits, code checks
  llm_providers/   Gemini client and automatic fallback to the local model
  llm_steps/       explainer and security triage (LLM, bounded, validated)
  nodes/, graph.py LangGraph nodes and the fixed workflow
  synthesis/       merge, scoring, verdict, Markdown report
  verifier.py      independent re-checks
  sandbox*.py      Docker sandbox runner and in-container entry point
  web/             FastAPI backend + static frontend (vanilla ES modules)
  demo/            demo scenarios, `demo prepare` / `demo check`
  cli.py, llm.py, config.py, schemas.py, observability/
eval/              benchmark generator, oracle, runner, metrics, reports, rescore
  results/         committed results; results/runs/ compact per-example runs
demo/replays/      recorded demo runs played back by the web UI
rules/             our Semgrep rules       docker/  sandbox image
tests/             unit tests (+ opt-in Docker and real-LLM tests)
docs/              spec, decisions, evaluation, setup, demo script
scripts/           toy repo builder, dataset download, check.sh, reproduce.sh
```

## Licences

- Our code and the Semgrep rules in `rules/python_security.yaml` were written for this project.
- Main dependencies: pydantic (MIT), networkx (BSD-3-Clause), tree-sitter and tree-sitter-python (MIT),
  lizard (MIT), radon (MIT), PyYAML (MIT), httpx (BSD-3-Clause), typer (MIT), python-dotenv
  (BSD-3-Clause), LangGraph (MIT), FastAPI (MIT), uvicorn (BSD-3-Clause), Semgrep (LGPL-2.1-or-later,
  used as a separate program in the sandbox), datasets and huggingface_hub (Apache-2.0).
- Data: SWE-bench (MIT); host repositories flask (BSD-3-Clause), requests (Apache-2.0), seaborn
  (BSD-3-Clause), used unmodified or with our injected branches, never redistributed in this repository.
- Model: Qwen2.5-Coder 7B via Ollama (Apache-2.0).

## Documentation map

| File | Content |
| --- | --- |
| `docs/PROJECT_SPEC.md` | Original specification, with an implementation-status block at the top |
| `DECISIONS.md` | Frozen decisions D1 to D10 and the decision log |
| `docs/EVALUATION.md` | Metric protocol, splits, TEST rules |
| `docs/DATASETS.md`, `docs/SETUP.md` | Data download; environment setup |
| `docs/DEMO.md` | The 5-minute demo script, preflight and fallback |
| `docs/WEB_API.md`, `docs/UI_CHECKLIST.md` | Web API reference; manual UI checks |

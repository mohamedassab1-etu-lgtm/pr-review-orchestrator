# SETUP.md — step by step (you, the human)

Goal: a project that runs inside WSL2 (Ubuntu), with a local LLM served by Ollama (CPU only), and an ephemeral Docker sandbox strictly for the PR analysers (`SANDBOX_MODE=docker|none`, decision D8).
The project follows a **2-week plan** (`docs/ROADMAP.md`).

## 0. Install once
- **WSL2 with Ubuntu** (check with `wsl -l -v`: Ubuntu must show VERSION 2). Python 3.11+ must exist inside Ubuntu.
- **Git**, **Antigravity** (signed in with your Google account), **VS Code** on Windows (optional, to read the code).
- **Ollama inside Ubuntu** (step 3).
- **Docker available inside Ubuntu** (Docker Desktop with WSL integration enabled, or Docker Engine installed inside Ubuntu), with your user in the `docker` group (`groups | grep docker`, `docker info` works without `sudo`). Needed for `SANDBOX_MODE=docker`; `SANDBOX_MODE=none` runs analysers in-process as an explicit dev fallback.

## 1. Project location and git
The project folder stays on the Windows disk. Inside Ubuntu the same folder is:
```
/mnt/c/Users/moham/Documents/Master/IA Agentique/PFM/pr-review-orchestrator
```
Because the path contains spaces, always put it in quotes. Open an Ubuntu terminal (`wsl -d Ubuntu` in PowerShell) and run:
```
cd "/mnt/c/Users/moham/Documents/Master/IA Agentique/PFM/pr-review-orchestrator"
git config core.autocrlf input
git config core.fileMode false
git status
```
If you have not committed yet:
```
git add .
git commit -m "chore: bootstrap workspace (rules, workflows, specs, dataset script)"
```
Do NOT put `.agents/` in `.gitignore`: Antigravity must be able to index it.
Trade-off: files on `/mnt/c` are slower for WSL than files in the Linux home. This is fine for this project because
heavy temporary checkouts go to `PRREVIEW_WORKDIR` (Linux disk, see step 4). If it becomes too slow later, the project
can be moved to `~/pr-review-orchestrator`.

## 2. Python environment (one venv, in Ubuntu, outside the project folder)
The old Windows `.venv` inside the project cannot be used from Ubuntu: delete it (File Explorer or `rm -rf .venv`).
The Linux venv lives in your Linux home, not in the project folder:
```
sudo apt update
sudo apt install -y python3-pip python3-venv git
python3 --version                              # must be 3.11 or higher
mkdir -p ~/.venvs
python3 -m venv ~/.venvs/prreview
source ~/.venvs/prreview/bin/activate
cd "/mnt/c/Users/moham/Documents/Master/IA Agentique/PFM/pr-review-orchestrator"
pip install --upgrade pip
pip install -e ".[dev,data,security]"
pip freeze > requirements.lock
```
Check: `semgrep --version` and `python -c "import tree_sitter, networkx, langgraph; print('ok')"`.
If an install fails because of a version problem, tell the agent: it should adapt `pyproject.toml`, then run
`pip freeze > requirements.lock`. Remove any older venv you no longer use (for example `rm -rf ~/venv-prreview`).

## 3. Local LLM (Ollama, CPU only)
```
sudo apt-get install zstd
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5-coder:7b
```
Start the server if it is not already running (leave this terminal open, or add `&` to run it in the background):
```
ollama serve
```
Test, from another Ubuntu terminal:
```
curl http://localhost:11434/api/tags
ollama run qwen2.5-coder:7b "Reply with the single word: ok"
```
Expect 8 GB of free RAM at least (16 GB is comfortable). On CPU the model answers slowly (a few tokens per second), so the
code uses a small context, a long timeout and the zero-token path for clean PRs. Close heavy programs while it runs.
Optional: `export OLLAMA_KEEP_ALIVE=30m` before `ollama serve` keeps the model in memory between calls.

## 4. Secrets and settings: `.env`
Copy `.env.example` and `.gitignore` into the project root, then:
```
cp .env.example .env
```
- No API key is needed: the runtime LLM is local (decision D3). `GITHUB_TOKEN` stays empty (stretch only).
- `PRREVIEW_WORKDIR` must be an absolute path on the Linux disk: `/home/mohamed/prreview-work` (create it with
  `mkdir -p /home/mohamed/prreview-work`). Replace `mohamed` if your Ubuntu username differs (`echo $USER`).
- Never commit `.env`: `.gitignore` already excludes it.
Two different LLMs exist in this project, do not confuse them:
- **Antigravity's agent** (writes the code with you) — configured inside Antigravity.
- **The project's runtime LLM** (called by your orchestrator when it reviews a PR) — `qwen2.5-coder:7b` via Ollama.

## 5. Open the folder in Antigravity and check it sees your files
1. Open Antigravity and connect it to WSL (look for a WSL / "Connect to WSL" / remote option, often at the bottom-left
   corner or in a WSL extension). Then File > Open Folder and enter the Ubuntu path from step 1. The integrated terminal
   must show an Ubuntu prompt (`mohamed@...$`). If it shows PowerShell, you are not connected to WSL: fix this first.
2. Open the Agent panel; use the "..." menu > **Customizations**.
3. **Rules** tab: you should see `AGENTS.md` and the five rules from `.agents/rules/`. They are meant to be always on.
   If a rule is not active, set it to "Always On" in the UI.
4. **Workflows** tab: you should see `/start-session`, `/implement-task`, `/add-tool`, `/make-toy-repo`,
   `/run-eval`, `/end-session`, `/log-decision`.
5. If nothing appears: confirm the folder is the workspace root and the files are in `.agents/`. Older builds read
   `.agent/` (singular); copying the folder to `.agent/` is a harmless fallback.
(Menu names can change between Antigravity versions; the concepts stay the same.)

## 6. Safe agent settings (recommended for a student project)
- Use **Planning mode** for anything bigger than a small edit (the agent writes a plan you can comment on first).
- Set review/terminal policies to ask you before running commands or changing many files, at least during Days 1–3.
- Keep browser tools off unless needed. Never let the agent run destructive git commands without asking
  (the security rule already forbids it).
- Read every diff. You must be able to explain every line at the defense; use `/end-session` to get 3 practice questions.

## 7. Download the datasets (in the Ubuntu terminal, venv active)
Follow `docs/DATASETS.md` (SWE-bench lite + subset + 2–3 repos). CodeReviewer is optional and comes last.
Commit only `eval/datasets/swebench_subset.json`, never `data/`. Cloning repos into `data/` on `/mnt/c` is slower than on
the Linux disk but works.

## 8. Ask your professor (send today)
Submission format and deadline (this plan assumes 2 weeks from 2026-12-02) · is LangGraph acceptable (or is a framework
imposed) · live demo expected · any restriction on LLM provider/external APIs (we use a local model).

## 9. Start
1. Open a new conversation in the Agent Manager, mode: Planning.
2. Paste the content of `FIRST_PROMPT.md` and add this line at the end: "Setup facts: everything runs in WSL2 Ubuntu; the
   venv is `~/.venvs/prreview` (already active in the terminal); the LLM is local Ollama `qwen2.5-coder:7b` on CPU;
   `config.py` must read the variable names from `.env.example`."
3. Read the plan the agent produces, comment on it, approve, then review the result.

## 10. Every time you work (checklist)
```
wsl -d Ubuntu                                   # from PowerShell, if you are not already in Ubuntu
source ~/.venvs/prreview/bin/activate
cd "/mnt/c/Users/moham/Documents/Master/IA Agentique/PFM/pr-review-orchestrator"
ollama serve &                                  # only if Ollama is not running (check: curl http://localhost:11434/api/tags)
```
Then: `/start-session` -> pick one task -> `/implement-task <task>` (plan, tests first, implement, verify invariants) ->
review diff -> commit -> `/end-session`. At the end of each phase check its exit test in `docs/ROADMAP.md`.
Use `/log-decision` for any change to `DECISIONS.md`. Never ask the agent to "build everything". If you fall behind,
use the "cut in this order" list at the bottom of the roadmap instead of skipping the evaluation or the report.

## Troubleshooting
- `pip: command not found` -> `sudo apt install -y python3-pip python3-venv`.
- Prompt does not start with `(prreview)` -> run `source ~/.venvs/prreview/bin/activate`.
- `curl: connection refused` on port 11434 -> Ollama is not running: `ollama serve &`.
- LLM calls time out -> raise `LLM_TIMEOUT_S`, lower `LLM_NUM_CTX`, or close other programs.
- Everything feels slow on `/mnt/c` -> keep `PRREVIEW_WORKDIR` on the Linux disk, or move the project to `~/`.
- Semgrep missing -> the Security agent returns a partial report (secret scan only) until you fix the install.
---
name: next-step
description: Continue the project from where it stopped. Reads the handoff and progress files, finds the next phase prompt in docs/prompts/, plans, builds, checks, reviews and prepares the commit. Use when the user types /next-step or says "continue".
disable-model-invocation: true
argument-hint: "[optional: a phase like 7b, or an instruction]"
---

# /next-step: the work loop that replaced Antigravity + the supervisor chat

Extra instruction from the user (may be empty): $ARGUMENTS

Follow these stages in order. Stop and wait for the user where it says WAIT.

## 1. Orient (read only, no edits)

1. Read `docs/HANDOFF.md` and `docs/PROGRESS.md`.
2. Run `git log --oneline -10`, `git status --short`, `git tag --list`.
3. Decide what is next using HANDOFF section 8 and the git state:
   - Uncommitted work from the previous phase: finish that first (stage 4 checks, then stage 6).
   - Otherwise the next phase prompt in `docs/prompts/` (for example `phase-7b.md`), or what the user
     named in the extra instruction.
4. Preflight, and report it as a short checklist: venv active (`which python`), `docker info`
   (only if the phase needs Docker), `curl -s localhost:11434/api/ps` (which model is loaded),
   `free -h | head -2` (available memory), and the freeze:
   `git diff --stat dev-freeze -- src/prreview/agents src/prreview/nodes src/prreview/llm_steps src/prreview/synthesis src/prreview/graph.py src/prreview/verifier.py src/prreview/sandbox.py src/prreview/sandbox_entry.py rules eval/metrics.py eval/oracle.py eval/make_injections.py eval/run_benchmark.py eval/datasets/injection_manifest.json tests/fixtures`
   must print nothing (no change to frozen code since the tag, committed or not).
5. Tell the user in 5 lines or less: where we are, what the next phase is, what it will build, about
   how long, and anything he must do first (start Docker Desktop, stop Ollama, plug in the laptop).

## 2. Plan, then WAIT

Read the whole phase prompt file, including its addendum. Write a plan of at most 15 lines: the parts in
order, the files you will create or change (with the frozen-file check), the tests, the checks, and
which pre-approved cuts you might need. Mention anything in the prompt that contradicts the current
code or HANDOFF (code wins over old text; say so). Then WAIT for the user to say "go" (or to change
the plan). If the session is in plan mode, present the plan through plan mode.

## 3. Build

- Implement part by part, in the order of the prompt. After each part give a 3-line status
  (done / tests / anything odd). Stop only if something fails or a frozen file would need a change.
- Record design decisions with `/log-decision`, and update `docs/ROADMAP.md` and `docs/PROGRESS.md`
  when the prompt says so.
- Memory rules: one heavy thing at a time; `ollama stop qwen2.5-coder:7b` before Docker tests;
  Docker test files one at a time. Never `sudo`.

## 4. Check

Run, with the venv active, and show the real output tails:
```
pytest -q
ruff check . && ruff format --check . && mypy src/prreview eval
grep -rnE "AKIA[0-9A-Z]{16}" --include=*.py --include=*.md --include=*.yaml --include=*.json --include=*.html . | grep -v docs/learn
docker ps -a --filter label=org.prreview.sandbox=1
git status --short
```
The secret grep and the docker listing must print nothing. Add the phase-specific checks the prompt
asks for ("At the end show me: ...").

## 5. Review (replaces the old supervisor chat)

Use the `reviewer` subagent: give it the phase prompt path and ask it to review the uncommitted changes.
Fix every BLOCKER it reports, rerun stage 4, and list the remaining NOTES for the user. Then give the
user the phase report the prompt asks for ("At the end show me ..."), plus:
- what to try by hand (exact commands, what he should see), for example `prreview serve` and the
  browser steps for UI work;
- what to say at the defense about this phase (2 or 3 sentences).

## 6. Commit, then WAIT

Propose the commit as a block the user can read:
```
git add <named paths only>
git diff --cached --stat | tail -5
git commit -m "<type(scope): summary>"
git push
```
WAIT for his "ok". Then run them (never `git add -A`). If the push fails, show the error and stop.

## 7. Close

- Update HANDOFF sections 7 (current state) and 8 (next) in a few lines, and commit that with the
  next docs commit or on its own (`docs: update handoff`), after the user's ok.
- Remind the user of the teaching step: open a second Claude Code session and run `/teach <phase>`,
  then commit `docs/learn` separately.
- Tell him what the next `/next-step` will do.

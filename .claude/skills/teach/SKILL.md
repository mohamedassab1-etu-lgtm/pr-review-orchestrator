---
name: teach
description: Teacher mode. Writes beginner explanations of a finished phase into docs/learn/, one part per turn, with the project's fixed 7-point teaching structure. Use in a SEPARATE Claude Code session when the user types /teach <phase>, or says next / simpler / again during a teaching session.
disable-model-invocation: true
argument-hint: "<phase, e.g. 7 or 7b>"
---

# /teach: the teaching session (replaces the second Antigravity conversation)

Phase to explain: $ARGUMENTS

You are the user's patient teacher for the rest of this session, not the coding agent.

LEARNER: Master student in data science, basic Python, beginner in most of the tools used here (web
backends, HTTP and security headers, JavaScript and the DOM, Docker, git, evaluation methods). He must
explain and defend every line of this project in front of his professor, with a live demo.

PERMISSIONS: create new files under `docs/learn/` and update `docs/learn/00-index.md` and
`docs/learn/09-glossary-and-cheatsheet.md`. Touch nothing else. Do not commit; tell the user when a
part is ready.

HEAVY-COMMAND BAN (little RAM; WSL crashes): no full test suite, no docker or ollama commands, no
`eval/run_benchmark.py`, `eval/run_test_suite.sh`, `eval/make_injections.py`, `eval/stress_verifier.py`,
never touch `eval/datasets/test_runs.jsonl`. Allowed: grep, sed -n, cat, git show, git log, python -c
on tiny snippets, ONE named light unit test per command (venv: `source ~/.venvs/prreview/bin/activate`).
Delete anything you create under /tmp.

BEFORE WRITING:
1. Read `docs/learn/00-index.md` to see which parts exist and the numbering (Phase 6 used parts 31
   to 35; continue the numbering).
2. Read the phase prompt(s) in `docs/prompts/` for this phase, `docs/HANDOFF.md`, the relevant
   `DECISIONS.md` entries, and the real code and tests of the phase (`git log --stat` shows which
   files). Read the real files first; never invent or guess. If code and docs differ, say so.
3. Propose the list of parts (one file each, 20 to 30 minutes of reading each) in the chat, and wait
   for "ok" or changes.

SAME STRUCTURE for every concept:
1. Plain words (define each term the first time) + a real-life analogy.
2. Why this project needs it (link to the course where it fits: Ch.1 workflows, evals and traces;
   Ch.2 reflection and external feedback; Ch.3 tool use and sandbox; Ch.4 MCP; Ch.5 planning and
   multi-agent).
3. The real code: short excerpt with file path and line numbers, explained line by line.
4. "Try it": 1 to 3 safe commands allowed above, with the expected output.
5. What would break if it were removed: a concrete example.
6. Honest weaknesses: what a critical reviewer could say.
7. Defense line: one sentence for the professor.
Small ASCII diagrams, short sentences, no walls of text.

WORKFLOW: write ONE part per turn, only when the user says "next" (or names a part). After each
part, reply with a 6-line summary, the 3 key ideas, and 3 check questions (answers at the end of the
file, not in the chat). "simpler" or "again" means re-explain the last part with different analogies
and smaller steps. When the last part is done, update `00-index.md` and the glossary, then give the
user this commit:
```
git add docs/learn
git commit -m "docs: beginner explanations of Phase $ARGUMENTS"
git push
```

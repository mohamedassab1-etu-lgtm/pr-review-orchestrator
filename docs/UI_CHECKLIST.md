# UI checklist (Phase 7b)

Manual checks for the web UI. Do them in Chrome, Edge or Brave on Windows; the server runs in WSL.
Take a screenshot at each step marked [shot] and save it in `docs/screenshots/` (about 1100 to 1400 px wide).
Six reference screenshots from the 2026-12-12 check are already there (review, result, evaluation,
benchmark, about; light and dark).

After editing a static file, reload with Ctrl+Shift+R: the browser may keep the old file in its cache.

## 0. Start

```bash
source ~/.venvs/prreview/bin/activate && prreview serve
```

Expected: the terminal prints `PR Review Web UI listening on http://127.0.0.1:8765/?token=...`.
Open that exact URL.

- The address bar changes to `http://127.0.0.1:8765/#/review` (the token is removed).
- Open `http://127.0.0.1:8765/` in a NEW private window: you see "This page needs the launch link".

## 1. Header

- Left: "PR Review Orchestrator", with "architectural regression review" below it.
- Navigation: Review, Evaluation, Benchmark, About; the current page is underlined.
- Status pill: a coloured dot and the text "System ready", "Check system" or "System problem".
  Click it: the popover lists Docker, the sandbox image, Ollama (with the loaded model) and memory.
  Press Escape: it closes and the focus returns to the pill.
- Theme button (moon or sun): switches light and dark. Reload the page: the choice is kept.

## 2. Review: a tools-only run on `regress/ar1-cycle` [shot light] [shot dark]

1. Left, tab "Scenarios", group "Regressions": click "New import cycle"
   (branch `regress/ar1-cycle`, chip "expects Comment").
   Below the tabs: "Selected: regress/ar1-cycle  7dff276fa..bf9b74ff2".
2. Options: click "Tools only (fast)". Expected: "Verifier" on; "Use the local LLM" off; Explain,
   Security triage and Write the summary greyed out.
3. Sandbox: choose "None (host)" (or "Docker sandbox" if the status pill is green and the image is
   present). With Docker selected and the image missing, an amber "Docker is not ready" box explains why.
4. Click "Run review".
   - The pipeline boxes turn from dashed "waiting" to "running" (blue outline) and then "done" with a
     duration, shown with a small check icon under the name. The three analysts run side by side.
     The page scrolls to the pipeline. The timer counts up.
   - With a screen reader, each finished stage is announced.
5. After 5 to 15 seconds:
   - A verdict banner "Comment" with a speech-bubble icon, an amber left edge and the text "Mergeable,
     but the findings below deserve a look first." The gauge shows 27 out of 100.
   - "Read before trusting this report" (amber) lists "NOT SANDBOXED: ..." first when the sandbox
     is None, then the Verifier line.
   - Findings: 1 is "medium · New dependency cycle involving myapp.services.orders ->
     myapp.services.notifications", `src/myapp/services/orders.py:7`, badge "verifier: confirmed";
     2 is "low · DEBT · Untested change".
   - Click finding 1: explanation, the evidence "Dependency cycle" with the cycle
     `notifications → orders → notifications`, the verifier re-check, and "Raw evidence JSON" (closed).
   - Dependency graph: two module boxes side by side; the red curved arrow on top orders → notifications is the import added by
     the PR; the dashed blue arrow below is the existing import. Hover a box: the full module name.
   - Cost: elapsed time, 0 LLM calls, 0 tokens, a bar per stage (security is the longest).
6. Buttons: "Download JSON" and "Download Markdown" save files; "Copy as PR comment" shows "Copied"
   (paste it in a text editor to check); "Print / PDF" opens the print dialog with no header or left
   column and every finding expanded. [shot of the print preview]
7. Filters: choose severity "medium": "1 of 2 shown".

## 3. Review: other sources

- "Benchmark" tab: 48 examples; filters by split and type; unavailable examples are greyed out
  with a tooltip.
- "Scenarios" tab: a "Demo" group comes first with the seven `demo/*` scenarios once
  `prreview demo prepare` has run (otherwise only the toy groups).
- "Replays" tab: ten recorded runs after `prreview demo prepare` ("No recorded runs yet" before). Choose
  one, choose 1x / 4x / Instant above the pipeline, click "Play replay". The banner says "REPLAY of a recorded
  run". "Download Markdown" is disabled (not recorded).
- "Custom" tab: type `abc` as base, then click "Use this PR": a red message under the field. A
  relative path is refused the same way.
- Cancel: start a run with the LLM on, then click "Cancel" during the run: the state says
  "Cancelled" and the running boxes show "cancelled".

## 4. Evaluation [shot light] [shot dark]

- The switch "TEST (reported)" / "DEV (used for tuning)", with one sentence explaining the split.
- TEST headline: micro F1 0.966, 95% CI [0.880, 1.000]; precision 0.933, recall 1.000; next to it
  macro F1 1.000, false positives per clean PR 0.10, verdict accuracy 1.000, AUC 0.993.
- Configuration table: B1, A1, A2 and B3 identical; B0 micro F1 0.229.
- "How to read this page" box: statements (a) to (g), including the cache note for B3.
- Per-type table: six types at F1 1.000, plus the "Other" row: "false positives: AR4 ×1".
- Paired differences: three intervals at 0, and B3 − B0 at +0.737 with its interval right of zero.
- Verifier stress test: 30 tampered, 30 dropped, 0 wrongly confirmed, 30 kept without the Verifier.
- Errors: B3 shows 1 false positive `gold_mwaskom__seaborn_3190`; clicking it opens the explorer on it.
- Switch to DEV: the numbers change (micro F1 0.963) and "Paired comparisons were computed for TEST only."

## 5. Benchmark [shot]

- Line "48 examples: 24 DEV and 24 TEST"; bars by type and by host.
- Type in the search box `seaborn`: the table filters.
- Click a row: on the right, its label (file, edge, layers, expected minimum verdict) and its outcome in
  each configuration (TP, FN, FP or clean). "Run live" opens Review with this example selected.
- Examples whose worktree is not on this machine say "not on this machine" under the id, and their
  "Run live" button is disabled.
- Evaluation page, Errors, False positives: the id `gold_mwaskom__seaborn_3190` opens this page with
  that example selected (FP in every configuration).

## 6. About [shot]

- The pipeline drawing, with the Docker sandbox and LLM steps marked; the 7 invariants; the container
  flags; what stays on the host; the web protections; the data used; the deferred list; version, commit
  and tags.

## 7. Accessibility and layout

- Press Tab from the top: "Skip to content" appears first; every control shows a visible focus ring.
- Tabs on Review: the left and right arrow keys move between Scenarios, Benchmark, Replays and Custom.
- Make the window 360 px wide (DevTools device toolbar): there is no horizontal page scroll; the
  columns stack. [shot mobile]
- Windows setting "Show animations" off (reduced motion): the running box does not pulse.

## 8. Security spot checks

- DevTools Console: no error and no CSP violation on any page.
- DevTools Network: every request goes to `127.0.0.1:8765`; nothing to any other host.

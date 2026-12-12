# Part 41 — The Pages: Live Pipeline, Verdict, Findings, Dependency Graph, Replays, Evaluation

**Estimated reading time:** 30 minutes
**Phase:** 7b (frontend), commit `d035e18`
**Files:** [`components/pipeline.js`](../../src/prreview/web/static/components/pipeline.js),
[`components/verdict.js`](../../src/prreview/web/static/components/verdict.js),
[`components/findings.js`](../../src/prreview/web/static/components/findings.js),
[`components/result.js`](../../src/prreview/web/static/components/result.js),
[`components/depgraph.js`](../../src/prreview/web/static/components/depgraph.js),
[`views/review.js`](../../src/prreview/web/static/views/review.js),
[`views/evaluation.js`](../../src/prreview/web/static/views/evaluation.js),
[`styles.css`](../../src/prreview/web/static/styles.css), [`docs/UI_CHECKLIST.md`](../../docs/UI_CHECKLIST.md),
screenshots in [`docs/screenshots/`](../../docs/screenshots/)

Part 40 gave you the safe building blocks. This part walks through what the professor actually **sees**, and for each
piece answers one question: *where does this number or colour come from?* The answer is always "from the backend's
data, never invented by the page". That is invariant 4 (verdict and score computed by code) carried all the way to the
screen.

```text
Review page
+---------------------------+-----------------------------------------------------------+
| Choose a PR               |  LIVE PIPELINE   ingest > plan > [dep|debt|sec] > join >  |
|  tabs: Scenarios |        |                  enrich > verify > synthesize   00:07     |
|   Benchmark | Replays |   |-----------------------------------------------------------|
|   Custom                  |  VERDICT BANNER  (icon + word + colour)     [ gauge 27 ]  |
| Options: sandbox, LLM,    |  notices (amber)                                          |
|  triage, verify, ...      |  FINDINGS  severity, category, path:line, badges          |
| [Run review] [Cancel]     |  DEPENDENCY GRAPH  (from evidence)                        |
|                           |  cost strip, Download JSON / Markdown, Copy, Print / PDF  |
+---------------------------+-----------------------------------------------------------+
```

---

## 1. The live pipeline diagram

### In plain words
Nine boxes, one per node of the fixed LangGraph (Part 21), each with a state: `pending`, `running`, `done`, `partial`,
`failed`, `skipped`. They light up as SSE `stage` events arrive (Part 38).

**Analogy.** The departure board at an airport. The board does not fly planes; it shows what the tower reports. If the
tower says "flight landed", the board updates. The board also guesses "boarding" for the next flight once the previous
one has left the gate.

### The real code
The diagram mirrors `graph.py` with a dependency list, `pipeline.js` lines 9-19:

```js
9   export const NODES = [
10    { name: "ingest", label: "Ingest", deps: [] },
11    { name: "plan", label: "Plan", deps: ["ingest"] },
12    { name: "dependency", label: "Dependency", deps: ["plan"] },
13    { name: "debt", label: "Debt", deps: ["plan"] },
14    { name: "security", label: "Security", deps: ["plan"] },
15    { name: "join", label: "Join", deps: ["dependency", "debt", "security"] },
16    { name: "enrich", label: "Enrich", deps: ["join"] },
17    { name: "verify", label: "Verify", deps: ["enrich"] },
18    { name: "synthesize", label: "Synthesize", deps: ["verify"] },
19  ];
```

A subtle point, written at the top of the file (lines 2-3): the backend writes a trace line when a node **finishes**
(`@traced()` writes after the node returns, Part 21). So nobody ever says "verify is now running". The page **infers** it,
`promote()`, lines 81-90:

```js
83    for (const node of nodes.values()) {
84      if (node.state !== "pending") continue;
85      if (node.def.deps.every((d) => FINISHED.has(nodes.get(d).state))) {
86        node.state = "running";
```

"A node is running when everything it depends on has finished." That is exactly the rule LangGraph follows, so the
inference matches reality. It also shows the three analysts running **at the same time** after `plan`, which is the
parallelism you defend in Part 22.

Mapping an event to a state, `stateFromEvent`, lines 25-32: `metrics.skipped === 1` means **skipped** (the 7b addendum:
"skipped analysts arrive with metrics skipped=1", for example the Synthesizer when the LLM is off), `ok` means done,
`partial` means partial, anything else is failed. Each box then shows its duration from the trace (`seconds`), and an
error, if any, as a hover title (line 121).

`finish(runStatus)` (lines 127-139) handles the end: if the run failed, boxes still "running" become failed; if it was
cancelled, they go back to grey with the word "cancelled". The diagram never claims a node finished when the trace did not
say so.

### Accessibility
Every state change is also **announced** for screen readers: `onStage` in `review.js` (lines 490-493) calls
`announce("Verify done in 0.95 s")`, which adds a line to the hidden `aria-live="polite"` region in `index.html` (line 35).
An **ARIA live region** is an element whose changes a screen reader reads aloud without the user moving focus. Each box
also has an `aria-label` like "Verify: done, 0.95 s" (line 78), and colour is never the only signal: each state has an icon
and a word.

### Defense line
"The diagram mirrors the fixed graph with a dependency list; because a trace line is written when a node finishes, the page
infers 'running' as 'all dependencies finished', which is LangGraph's own rule, so the parallel analysts appear running
together."

---

## 2. The verdict banner and the impact gauge

### In plain words
The big coloured block with the verdict (Approve / Comment / Request changes / Block), its meaning, the summary, and a
half-circle gauge from 0 to 100.

### Why it is designed this way
- **Never colour alone** (7b prompt): about 1 in 12 men has some colour-vision deficiency, and a projector washes colours
  out. So every verdict has a colour **and** an icon **and** a word (`verdict.js` line 55:
  `icon(info.icon), h("span", { text: info.label })`).
- The kicker line says **"Verdict (computed by code)"** (line 47). That sentence is a defense point on screen: the LLM never
  chose it (invariant 4).
- For a replay, the kicker instead says **"REPLAY of a recorded run · <name> · recorded <date>"** (line 46), as the 7b prompt
  required. Nobody can mistake a replay for a live run.

### The gauge math
`impactGauge`, `verdict.js` lines 14-37. The arc is half a circle of radius `R = 62`, so its length is `π × R ≈ 194.8`.
The filled part is drawn with an SVG trick, `stroke-dasharray` ("draw this many units of line, then this many units of
gap"):

```js
29      "stroke-dasharray": `${((value / 100) * ARC_LENGTH).toFixed(2)} ${ARC_LENGTH.toFixed(2)}`,
```

For impact 27: draw `0.27 × 194.8 = 52.6` units, then a gap as long as the whole arc. So exactly 27 % of the arc is coloured.
Line 15 clamps the value to 0-100, so a bad value cannot draw outside the gauge. The number itself is printed in the middle
from `final.impact_score`: the page draws the score, it never computes it.

### Defense line
"The banner pairs colour with an icon and a word, labels the verdict as computed by code, and marks replays explicitly; the
gauge fills exactly score/100 of the arc using the score from `final.json`."

---

## 3. Notices and findings

### Notices
`result.js` lines 26-50 show `final.notices` (strings produced by the backend: "NOT SANDBOXED", analyst failures, LLM budget
reached...) in an amber box, sorted so that `NOT SANDBOXED` comes first and failures or budget notices next (line 28). A
reader must see first the things that change how much to trust the report.

### Findings
`findings.js` builds one expandable line per finding, **in the order of the report** (the backend ranks them). Collapsed:
severity chip, category, title, `path:line`, confidence. Expanded: explanation, suggestion, a readable evidence view, and the
raw JSON at the bottom (collapsed). Filters by severity and category sit above the list.

The **badges** are read from the evidence, not computed by the page. `badges(f)`, lines 111-130:

```js
113    const verify = evidenceOf(f, "recheck");                 // added by the Verifier (Part 26)
116      ... st === "confirmed" ? "verifier: confirmed" : st === "inconclusive" ? "verifier: downgraded" : ...
119    const triage = evidenceOf(f, "triage_verdict");          // added by the LLM triage (Part 18)
122      ... text: `LLM triage: ${v}`                            // e.g. "LLM triage: true_positive"
124    const cluster = evidenceOf(f, "cluster");                // added by merge (Part 23)
126      ... text: `cluster of ${cluster.data.members.length}`
128    if (f.introduced_by_pr === false) ... "pre-existing (not scored)"   // invariant 3, delta-only
```

So each badge is a direct view of a machine fact attached to the finding (invariant 2: evidence-grounded findings). The badge
`LLM triage: false_positive` is drawn with the warning style.

> **Doc vs code note (also in `docs/HANDOFF.md`, "Open notes").** The 7b prompt listed "triage downgrades" among the
> notices. In practice a triage downgrade is visible as this **badge and in the finding's evidence**, not as a line in the
> notices box, because the notices are produced by frozen backend code that does not emit one. If asked during the demo,
> expand the finding and point at the `triage_verdict` evidence.

### Exports
`result.js`: **Download JSON** (the `final.json`), **Download Markdown** (`report.md`), **Copy as PR comment** (copies the
Markdown with `navigator.clipboard.writeText`, line 56; a note says nothing is ever posted to GitHub, D9), and **Print / PDF**
(the browser's print dialog; the print stylesheet hides the menus and buttons, and `app.js` lines 86-99 open every collapsed
section before printing so the PDF contains everything).

### Defense line
"Notices put trust-changing warnings first, and every badge on a finding (verifier status, LLM triage, cluster size,
pre-existing) is read directly from that finding's evidence, never computed by the page."

---

## 4. The dependency graph: drawn only from evidence

### In plain words
A small picture of the modules involved in a cycle or a layer violation, with the import added by the PR in red. It answers
the professor's "show me the cycle" in one glance.

**Analogy.** A police sketch drawn only from the witness statements on file. If the file has no statement, the artist says
"no description available" rather than drawing a face from imagination.

### The real code
`graphModel(f)`, `depgraph.js` lines 23-55, looks at a finding's evidence and builds a picture model **only** from it:

```js
26    if (ev.kind === "cycle" && Array.isArray(d.cycle_path) && d.cycle_path.length >= 2) {
27      const path = d.cycle_path;
28      const nodes = [...new Set(path)];
29      const added = new Set((d.added_edges || []).map(([u, v]) => key(u, v)));
        ...
33        edges.push({ u: path[i], v: path[i + 1], cls: added.has(k) ? "added" : "cycle" });
36      return { layout: "circle", nodes, edges, changed, caption: `Import cycle through ${nodes.length} modules. ...` };
38    if ((ev.kind === "layer_violation" || ev.kind === "layer_bypass") && Array.isArray(d.edge)) {
        ...                                                   // layout: "layers", one row per layer
54    return null;                                            // no graph evidence: no picture
```

- **Cycle evidence** (AR1, Part 13): `cycle_path` is the loop of modules; `added_edges` are the imports the PR added. An edge of
  the loop that is in `added_edges` is drawn red (`added`); the others grey (`cycle`).
- **Layer evidence** (AR2 violation, AR6 bypass): `edge` is the import, `layers` the two layer names, `skipped_layers` the layers
  jumped over. Each layer becomes a horizontal band; for a violation the higher layer is drawn on top, so the red arrow visibly
  points **up** (line 45). That is the whole meaning of a layer violation: imports must point down.
- **Edge direction** follows the project convention, `u -> v` means "u imports v" (rule 01, line 3 of the file). The hover title
  of each edge says it in words: "myapp.services.orders imports myapp.services.notifications (added by this PR)".
- **Deterministic layout**: no random physics simulation. Cycle nodes sit at equal angles on an ellipse (lines 61-77; two nodes
  side by side), layer nodes on their row (lines 79-93). The same finding always gives the same picture, which matters for
  screenshots and rehearsals.
- Long module names are shortened in the middle (`truncateMiddle`, keeping both ends) and the full name is in a hover `<title>`.
- No graph evidence at all (coupling, blast radius, debt, security findings): a clear message (lines 190-199) explains that
  those findings are measured numbers shown in their evidence. Nothing is invented to fill the space.

All text in the SVG goes through `s(..., { text: ... })`, which is `textContent` (Part 40). A module name from a hostile repo
cannot become markup inside the graph either.

### Defense line
"The graph is drawn only from a finding's machine evidence (cycle path and added edges, or the edge and its layers) with a
deterministic layout; the added import is red, and a finding without graph evidence gets a message, never an invented picture."

---

## 5. Replay playback: a demo that cannot fail

### In plain words
Choosing a **replay** (Part 39) plays a recorded `trace.jsonl` through the **same** pipeline component, at 1x (real recorded
timings), 4x, or instantly, then shows the recorded `final.json` through the **same** result panel. Same code path as a live run,
so what the professor sees in a replay is exactly what a live run looks like.

### Why this project needs it
On this laptop, the first LLM call after loading the model takes about 2 minutes, and Docker Desktop sometimes disappears under
load (`docs/HANDOFF.md` section 2). A 5-minute demo cannot depend on that. The 7b prompt put replay playback on the "never cut"
list, and `docs/DEMO.md` makes it the first fallback.

### The real code
`playReplay`, `review.js` lines 587-638 (shortened):

```js
591    detail = await apiGet(`/replays/${encodeURIComponent(sel.id)}`);
601    const trace = [...(detail.trace || [])].filter((t) => t.node).sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
602    const times = trace.map((t) => Date.parse(t.ts));
603    const t0 = trace.length ? times[0] - (Number(trace[0].seconds) || 0) * 1000 : 0;
       ...
625    if (!Number.isFinite(speed.factor) || !trace.length) {   // "Instant"
626      trace.forEach(onStage);
628      finish();
629      return;
630    }
632    trace.forEach((t, i) => {
633      const delay = Math.max(0, (Number.isNaN(times[i]) ? 0 : times[i] - t0) / speed.factor);
634      state.timers.push(setTimeout(() => onStage(t), delay));
635    });
```

- **601**: trace lines sorted by their timestamp `ts`.
- **603**: the start time `t0` is the first line's timestamp **minus its duration** (the first node had already been running for
  `seconds` when its line was written).
- **633**: each line is replayed after `(its time - t0) / speed` milliseconds. At 4x, a node that finished 6.73 s into the run
  appears after 1.68 s.
- **634**: `setTimeout` is given a **function**, never a string (a string timer is a forbidden API, Part 40). The timers are
  stored so Cancel or leaving the page clears them (`stopReplay`, lines 640-643).
- `onStage` is the very same function the live stream calls (lines 490-493). One component, two sources.
- `finish()` draws the result with `replay: { name, recordedAt }`, which switches the banner kicker to "REPLAY of a recorded run".

### Try it
Compute the replay schedule of the `cycle` replay yourself (reads one committed file):
```bash
source ~/.venvs/prreview/bin/activate && python -c "
import json
from datetime import datetime
tr = [json.loads(l) for l in open('demo/replays/cycle/trace.jsonl') if l.strip()]
tr.sort(key=lambda t: t['ts'])
ts = [datetime.fromisoformat(t['ts']).timestamp() for t in tr]
t0 = ts[0] - tr[0]['seconds']
for t, x in zip(tr, ts): print(f\"{t['node']:11} {t['status']:8} at 1x {x-t0:6.2f}s  at 4x {(x-t0)/4:6.2f}s\")
"
```
Expected:
```text
ingest      ok       at 1x   0.02s  at 4x   0.00s
plan        ok       at 1x   0.02s  at 4x   0.00s
debt        ok       at 1x   1.11s  at 4x   0.28s
dependency  ok       at 1x   2.04s  at 4x   0.51s
security    ok       at 1x   6.73s  at 4x   1.68s
join        ok       at 1x   6.73s  at 4x   1.68s
enrich      ok       at 1x   6.74s  at 4x   1.68s
verify      ok       at 1x   7.69s  at 4x   1.92s
synthesize  ok       at 1x   7.69s  at 4x   1.92s
```
Read it critically: the whole run with LLM steps took under 8 s, and `enrich` and `synthesize` took almost nothing. That is the
handoff's open note: **the `cycle` replay was recorded with a warm LLM cache**, so its LLM steps were cache hits. A cold live run
with the model would take minutes. Say so if you show it at 1x.

See the graph evidence the picture is drawn from (same replay):
```bash
source ~/.venvs/prreview/bin/activate && python -c "
import json
f = json.load(open('demo/replays/cycle/final.json'))
print('verdict', f['verdict'], 'impact', f['impact_score'])
for fd in f['findings']:
    print(fd['category'], [e.get('kind') for e in fd['evidence']])
    for ev in fd['evidence']:
        if ev.get('kind') == 'cycle': print('  cycle_path', ev['data']['cycle_path'], '| added', ev['data'].get('added_edges'))
"
```
Expected:
```text
verdict comment impact 27
AR1_cycle ['cycle', 'recheck']
  cycle_path ['myapp.services.notifications', 'myapp.services.orders', 'myapp.services.notifications'] | added [['myapp.services.orders', 'myapp.services.notifications']]
DEBT_untested ['tests_touched']
```
Two modules, so the graph draws them side by side with two curved arrows; the arrow `orders -> notifications` is red (added by
the PR), the other grey. The `recheck` evidence gives the badge "verifier: confirmed". `DEBT_untested` has no graph evidence, so
it is not in the graph's list.

Two light frontend tests (one per command):
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_frontend.py::test_replay_payload_has_fields_the_player_uses
```
```bash
source ~/.venvs/prreview/bin/activate && python -m pytest -q -p no:warnings tests/test_web_frontend.py::test_every_static_file_is_served_with_csp_and_right_type
```
Expected: `1 passed` each. The first builds a fake replay folder and checks the API gives the player what it needs (trace lines
with `ts`, `node`, `status`, `seconds`, in order). The second fetches every static file through the app and checks each comes
back with the CSP header and the right content type (`.js` as JavaScript, so the browser accepts it as a module).

### Defense line
"Replays feed a recorded trace through the same pipeline and result components as a live run, with the recorded timings at 1x, 4x
or instant, and the banner says 'REPLAY of a recorded run', so the demo works even when the machine is slow."

---

## 6. The Evaluation and Benchmark pages (short)

**Evaluation** (`views/evaluation.js`), fed by `/api/eval/summary` and friends (Part 39):
- A switch **TEST (reported) / DEV (used for tuning)**; if TEST is missing, the button reads "TEST pending" (line 319).
- Metric cards (micro F1, macro F1, FP per negative, verdict accuracy, ROC-AUC) with their stored 95 % intervals, a
  configuration table (B1, A1, A2, B3, B0), the per-type table, DEV versus TEST, latency and cost, the Verifier stress test, and
  an error dump that links each case to the Benchmark page.
- **Paired whiskers** (`whiskers`, lines 125-157): one horizontal line per comparison "B3 minus X", from the lower to the upper
  bound of the 95 % interval, a dot at the estimate, and a vertical zero line. "An interval that touches zero means no measurable
  difference" (line 374). You will see B3 minus B1, A1, A2 sitting exactly on zero, and B3 minus B0 far to the right
  (+0.737 [+0.524, +0.925], Part 35).
- The **"How to read this page"** box (lines 235-255) prints the seven honest statements the 7b addendum required, verbatim:
  B1, A1, A2 and B3 are IDENTICAL on detection; the Verifier's value is grounding (shown by the stress test numbers, read from the
  API); B3's 0 LLM calls is the cache (with the `cache_note` text from the API); TEST has 24 examples so intervals are wide; B0 sees
  only the diff; AR4 has no labeled positives and gives the 1 TEST false positive; SWE-bench only, with the cut items named.

Putting the limitations on the results page itself, next to the numbers, is a deliberate honesty choice: the professor reads the
caveat at the same moment as the number.

**Benchmark explorer** (`views/explorer.js`): summary bars by type, split and host, a filterable table of the 48 examples
(`/api/eval/manifest`), a detail panel with the label (file, edge, layers, expected minimum verdict) and per-configuration outcome,
and a **Run live** button that jumps to `#/review?...` with the example pre-selected (disabled with an explanation when the host
clone or branch is missing, using the `available` flag from Part 39).

**About** (`views/about.js`): static pipeline diagram, the 7 invariants (from `/api/about`, parsed from `DECISIONS.md`), the security
model, the data used and what was cut.

---

## 7. Look and feel: themes, responsiveness, reduced motion, print

All in `styles.css`, no inline styles (the CSP forbids them):
- **Themes** with **CSS variables** (named colours like `--bg`, `--text`, `--bad`): the dark theme is chosen from the system setting
  (`@media (prefers-color-scheme: dark)`, line 58) unless you clicked the toggle, which sets `data-theme` on the page and is
  remembered in `localStorage` (`app.js` lines 59-83).
- **Visible keyboard focus**: `:focus-visible { outline: 2px solid var(--focus); }` (line 105), and a "Skip to content" link as the
  first element (`index.html` line 13). You can drive the whole demo with Tab and Enter.
- **Reduced motion**: users who ask their system for less animation get none (`@media (prefers-reduced-motion: reduce)`, lines
  620-622); scrolling also checks it in JavaScript (`depgraph.js` line 221).
- **Print**: `@media print` (lines 626-640) switches to black on white and hides navigation, filters and buttons, so "Print / PDF"
  gives a clean report.
- **Responsive** from 360 px wide: the two columns stack on a narrow screen.

The 7b prompt's "must not look AI-made" bar was checked by hand with screenshots (`docs/screenshots/`: review light, result light,
evaluation dark, benchmark dark, about light and dark).

---

## 8. Honest weaknesses

1. **"Running" is inferred**, not reported. If the graph ever changed shape, `NODES` in `pipeline.js` would have to be updated by
   hand to match `graph.py`. The graph is frozen, so the risk is theoretical today.
2. **Triage downgrades are not in the notices box** (section 3 note), only in badges and evidence.
3. **The `cycle` replay was recorded with a warm cache**, so its 1x timings are much faster than a cold live run.
4. **No automated browser test.** The JavaScript is checked by the scans and the import-graph test (Part 40), and the pages by the
   manual checklist `docs/UI_CHECKLIST.md`. A layout bug would only be caught by a human looking.
5. **The graph covers only AR1, AR2 and AR6.** Coupling (AR3) and blast radius (AR4) are numbers in evidence; drawing them would need
   more evidence than the findings carry, and inventing it would break the "draw only from evidence" rule.
6. **The "synthesize" checkbox** on this page does nothing when the LLM is on (Part 38 note).

---

## 9. One-page recap

| Piece | Source of truth | One-sentence defense |
|---|---|---|
| Pipeline diagram | SSE `stage` events / replay trace | "Mirrors the fixed graph; 'running' = all dependencies finished, LangGraph's own rule." |
| Verdict banner | `final.verdict` | "Colour + icon + word, labelled 'computed by code', replays labelled as replays." |
| Gauge | `final.impact_score` | "Fills exactly score/100 of the arc; the page draws, never computes." |
| Notices | `final.notices` | "Trust-changing warnings first: NOT SANDBOXED, failures, budget." |
| Badges | each finding's `evidence` | "Verifier, triage, cluster and pre-existing badges are views of machine facts." |
| Dependency graph | `cycle` / `layer_*` evidence | "Drawn only from evidence, deterministic layout, red = import added by the PR." |
| Replay | `demo/replays/<name>` | "Same components as live, recorded timings, clearly labelled." |
| Evaluation page | `/api/eval/*` | "TEST and DEV with intervals, whiskers, and the honest caveats next to the numbers." |

---

## Check Questions

1. The backend writes a trace line only when a node finishes. How does the diagram still show `verify` as "running", and why is
   that inference correct for this project?
2. Where do the badges "verifier: confirmed" and "LLM triage: true_positive" come from, and which invariant does that respect?
3. Why can the replay of `cycle` not be used as evidence of how fast a live run with the LLM is?

<details>
<summary>Answers to Check Questions (click to expand)</summary>

1. `promote()` in `pipeline.js` (lines 81-90) marks a pending node as running as soon as every node in its `deps` list has finished
   (`done`, `partial` or `skipped`). When the `enrich` line arrives, `verify` (deps: `["enrich"]`) becomes running. It is correct
   because the graph is fixed (Part 21) and LangGraph starts a node exactly when its predecessors are done; the `NODES` list mirrors
   `graph.py`, including the three analysts that all depend only on `plan` and therefore run together.
2. From the finding's own evidence: `recheck` evidence added by the Verifier (`data.status` = `confirmed`) and `triage_verdict` evidence
   added by the LLM triage (`data.verdict`), read by `badges(f)` in `findings.js` (lines 111-130). The page computes nothing; it shows
   machine facts attached to the finding. That respects **invariant 2** (evidence-grounded findings) and, for the verdict next to them,
   **invariant 4** (computed by code).
3. Its trace shows the whole run finishing in about 7.7 s, with `enrich` and `synthesize` taking almost no time: the LLM answers were
   **cache hits** (the handoff notes the `cycle` replay was recorded with a warm cache). A live run with a cold cache calls Ollama, and the
   first call after loading the model takes about 2 minutes on this CPU. The replay shows the real sequence of nodes and the real result,
   not the cold-run timing.

</details>

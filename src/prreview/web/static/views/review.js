// Review page. One stage fills the first screen and has three states: the question, the running pipeline,
// the verdict. The wave behind it stays the same drawing throughout. Results and the PR list follow below.

import { apiGet, apiPost, apiText, streamRunEvents } from "../api.js";
import { h, clear, announce } from "../components/dom.js";
import { icon } from "../components/icons.js";
import { AGENT_NAMES } from "../components/agents.js";
import { createPipeline } from "../components/pipeline.js";
import { resultPanel } from "../components/result.js";
import { verdictBanner, verdictChip } from "../components/verdict.js";
import { createWave, STAGE_X } from "../components/wave.js";
import { risingLines } from "../components/page.js";
import { reveal, scrollMode, stagger } from "../components/motion.js";
import { scenarioText } from "../components/scenario-text.js";
import { getStatus, onStatus } from "../components/status.js";
import { categoryLabel, fmtClock, shortSha, fmtSeconds, plural } from "../components/format.js";

const SHA_RE = /^[0-9a-fA-F]{7,40}$/;
const SPEEDS = [
  { key: "1", label: "1x", factor: 1 },
  { key: "4", label: "4x", factor: 4 },
  { key: "instant", label: "Instant", factor: Infinity },
];

/** Day a replay was recorded, e.g. "12 Dec 2026", or "" when it was not stored. */
function recordedOn(meta) {
  const d = new Date(meta?.recorded_on || meta?.recorded_at || meta?.created_at || NaN);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-GB", { dateStyle: "medium" });
}

export function render(root, params) {
  const state = {
    selection: null,
    options: { mode: null, agents: true, llm: false, explain: false, triage: false, verify: true, synthesize: false },
    speed: "1",
    running: false,
    kind: null,
    left: false,
    abort: null,
    timers: [],
    runId: null,
    startedAt: 0,
    tick: null,
    status: null,
  };
  const disposers = [];

  // ---------- Stage ----------
  const wave = createWave({ count: 120 });
  const pipeline = createPipeline((lit) => wave.set({ lit }));
  const stageText = h("div", { class: "stage-text" });
  const stage = h("section", { class: "opening stage", "aria-label": "Review" }, wave.el, pipeline.el, stageText);
  wave.follow(stage);
  const runState = h("span", { class: "run-state" });
  const elapsed = h("span", { class: "elapsed", "aria-label": "Elapsed time", text: "0:00" });
  const speedBox = h("div", { class: "replay-controls hidden" });
  const hint = h("p", { class: "pipeline-hint hidden" });
  const agentNow = h("p", { class: "agent-now hidden" });
  const resultSlot = h("div");
  const errorSlot = h("div");
  const selSummary = h("div", { class: "selection-summary", "aria-live": "polite", text: "Nothing selected yet" });
  const runBtn = h("button", { class: "btn primary large", type: "button", text: "Run review", disabled: true });
  const cancelBtn = h("button", { class: "btn large", type: "button", text: "Cancel", disabled: true });
  const goTo = (el) => el.scrollIntoView({ behavior: scrollMode(), block: "start" });
  const chooseBtn = (text, primary) => h("button", { class: ["btn large", primary ? "primary" : ""], type: "button", text, on: { click: () => goTo(chooser) } });
  const demoBtn = h("button", { class: "btn large", type: "button", text: "Play a recorded run", disabled: true });

  function stageIdle() {
    stage.dataset.state = "idle";
    wave.set({ shape: "free", lit: [1, 1, 1], rough: 0, red: [47] });
    clear(stageText).append(
      risingLines("h1", "stage-title", ["What did this", h("span", {}, "pull request ", h("em", { text: "break?" }))]),
      h(
        "div",
        { class: "stage-foot" },
        h("div", { class: "btn-row" }, chooseBtn("Choose a pull request", true), demoBtn),
        h("p", { class: "stage-note", text: "Three analysts compare the code before and after. When the change adds a problem, a line turns red." }),
      ),
    );
  }

  function stageRun(title, kicker) {
    stage.dataset.state = "run";
    wave.set({ shape: "pipe", dark: true, rough: 0, red: [] });
    clear(stageText).append(
      h("p", { class: "stage-kicker" }, h("strong", { text: kicker }), runState),
      risingLines("h1", "run-title", [title]),
      hint,
      agentNow,
      errorSlot,
      h("div", { class: "stage-foot" }, h("div", { class: "btn-row" }, cancelBtn), elapsed),
    );
  }

  /** After a cancelled or failed run the stage keeps the pipeline as it stopped, and offers a way on. */
  function stageStopped() {
    stage.dataset.state = "stopped";
    cancelBtn.replaceWith(chooseBtn("Choose another pull request", true));
  }

  // ---------- Selection and run bar ----------
  function setSelection(sel) {
    state.selection = sel;
    clear(selSummary);
    if (!sel) {
      selSummary.textContent = "Nothing selected yet";
    } else {
      // Native append() would print a null child as the text "null", so add the SHA range only when present.
      selSummary.append(h("span", { text: "Selected: " }), h("strong", { text: sel.label }));
      if (sel.base) selSummary.append(h("span", { class: "mono", text: `  ${shortSha(sel.base)}..${shortSha(sel.head)}` }));
    }
    const isReplay = sel?.source === "replay";
    runBtn.textContent = isReplay ? "Play replay" : "Run review";
    if (isReplay) openOptions(false);
    replayNote.classList.toggle("hidden", !isReplay);
    speedBox.classList.toggle("hidden", !isReplay);
    optionsBtn.classList.toggle("hidden", isReplay);
    updateRunButtons();
  }

  function updateRunButtons() {
    runBtn.disabled = state.running || !state.selection;
    cancelBtn.disabled = !state.running;
  }

  // ---------- Choose a PR: tabs ----------
  const tabDefs = [
    { key: "scenarios", label: "Scenarios" },
    { key: "benchmark", label: "Benchmark" },
    { key: "replays", label: "Replays" },
    { key: "custom", label: "Custom" },
  ];
  const tabButtons = {};
  const tabPanels = {};
  const tablist = h("div", { class: "tabs", role: "tablist", "aria-label": "PR source" });
  for (const def of tabDefs) {
    const btn = h("button", { class: "tab", role: "tab", type: "button", id: `tab-${def.key}`, "aria-controls": `panel-${def.key}`, text: def.label });
    btn.addEventListener("click", () => selectTab(def.key));
    btn.addEventListener("keydown", (e) => {
      const i = tabDefs.findIndex((d) => d.key === def.key);
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        const next = tabDefs[(i + (e.key === "ArrowRight" ? 1 : tabDefs.length - 1)) % tabDefs.length].key;
        selectTab(next);
        tabButtons[next].focus();
        e.preventDefault();
      }
    });
    tabButtons[def.key] = btn;
    tabPanels[def.key] = h("div", { role: "tabpanel", id: `panel-${def.key}`, "aria-labelledby": `tab-${def.key}` });
    tablist.append(btn);
  }
  function selectTab(key) {
    for (const def of tabDefs) {
      const on = def.key === key;
      tabButtons[def.key].setAttribute("aria-selected", String(on));
      tabButtons[def.key].tabIndex = on ? 0 : -1;
      tabPanels[def.key].classList.toggle("hidden", !on);
    }
  }

  // A group of choice buttons where exactly one can be pressed.
  const allChoices = [];
  function choiceButton({ title, story, meta, aside, disabled, disabledReason, onPick }) {
    const btn = h(
      "button",
      { class: "choice", type: "button", "aria-pressed": "false", disabled: Boolean(disabled), title: disabled ? disabledReason : null },
      h("span", { class: "c-title", text: title }),
      aside || h("span"),
      story ? h("span", { class: "c-story", text: story }) : null,
      meta ? h("span", { class: "c-meta", text: meta }) : null,
    );
    btn.addEventListener("click", () => {
      for (const b of allChoices) b.setAttribute("aria-pressed", String(b === btn));
      onPick();
    });
    allChoices.push(btn);
    return btn;
  }

  // ----- Scenarios -----
  function renderScenarios(data) {
    const panel = clear(tabPanels.scenarios);
    const toy = data.toy || {};
    const demo = data.demo || {};
    if (!toy.available && !demo.available) {
      panel.append(h("div", { class: "empty" }, h("strong", { text: "Toy repository unavailable" }), toy.message || "The demo repository could not be built."));
      return;
    }
    const toyItems = toy.available ? toy.scenarios : [];
    const groups = [
      // Demo branches carry their own title and story (built by `prreview demo prepare`).
      { label: "Demo", items: demo.available ? demo.scenarios : [] },
      { label: "Regressions", items: toyItems.filter((x) => x.id.startsWith("regress/")) },
      { label: "Harmless changes (should approve)", items: toyItems.filter((x) => x.id.startsWith("harmless/")) },
    ].filter((g) => g.items.length);
    const list = h("ul", { class: "choice-list" });
    for (const g of groups) {
      list.append(h("li", { class: "list-group-label" }, h("h3", { text: g.label })));
      for (const sc of g.items) {
        const text = sc.title ? { title: sc.experimental ? `${sc.title} (experimental)` : sc.title, story: sc.story } : scenarioText(sc.id);
        const btn = choiceButton({
          title: text.title,
          story: text.story,
          meta: sc.branch,
          aside: verdictChip(sc.expected_verdict, "expects "),
          disabled: !sc.available,
          disabledReason: "Branch not found in the demo repository",
          onPick: () => setSelection({ source: "scenario", id: sc.id, label: sc.branch, repo: sc.repo, base: sc.base_sha, head: sc.head_sha, config: sc.arch_config, title: text.title }),
        });
        btn.dataset.scenario = sc.id;
        list.append(h("li", {}, btn));
      }
    }
    panel.append(reveal(list));
    stagger(list.children, 8);
  }

  // ----- Benchmark -----
  function renderBenchmark(items) {
    const panel = clear(tabPanels.benchmark);
    const splitSel = h("select", { "aria-label": "Split" }, h("option", { value: "", text: "Both splits" }), h("option", { value: "dev", text: "DEV" }), h("option", { value: "test", text: "TEST" }));
    const kinds = [...new Set(items.map((x) => x.kind))].sort();
    const kindSel = h("select", { "aria-label": "Type" }, h("option", { value: "", text: "All types" }), ...kinds.map((k) => h("option", { value: k, text: categoryLabel(k) })));
    const list = h("ul", { class: "choice-list" });
    function fill() {
      clear(list);
      const shown = items.filter((x) => (!splitSel.value || x.split === splitSel.value) && (!kindSel.value || x.kind === kindSel.value));
      for (const ex of shown) {
        const btn = choiceButton({
          title: ex.id,
          story: `${categoryLabel(ex.kind)} · ${ex.split.toUpperCase()} · host ${ex.host}${ex.label_summary?.file ? ` · ${ex.label_summary.file}` : ""}`,
          aside: ex.label_summary?.expected_min_verdict ? verdictChip(ex.label_summary.expected_min_verdict, ex.label_summary.expected_min_verdict === "approve_or_comment" ? "" : "≥ ") : null,
          disabled: !ex.available,
          disabledReason: "The host clone or the injected branch is missing on this machine",
          onPick: () => setSelection({ source: "benchmark", id: ex.id, label: ex.id, repo: ex.repo, base: ex.base_sha, head: ex.head_sha, config: ex.arch_config, title: ex.id }),
        });
        btn.dataset.bench = ex.id;
        list.append(h("li", {}, btn));
      }
      if (!shown.length) list.append(h("li", { class: "empty", text: "No example matches these filters." }));
    }
    splitSel.addEventListener("change", fill);
    kindSel.addEventListener("change", fill);
    panel.append(h("div", { class: "list-filter" }, splitSel, kindSel), list);
    fill();
    return { reveal(id) {
      splitSel.value = "";
      kindSel.value = "";
      fill();
      const btn = list.querySelector(`[data-bench="${CSS.escape(id)}"]`);
      if (btn && !btn.disabled) {
        btn.click();
        requestAnimationFrame(() => btn.scrollIntoView({ block: "center" }));
      }
    } };
  }

  // ----- Replays -----
  function renderReplays(data) {
    const panel = clear(tabPanels.replays);
    const items = data.replays || [];
    if (items.length) tabButtons.replays.replaceChildren("Replays", h("span", { class: "count", text: String(items.length) }));
    if (!items.length) {
      panel.append(
        h(
          "div",
          { class: "empty" },
          h("strong", { text: "No recorded runs yet" }),
          "Replays are saved under demo/replays/. Each one plays back a real run with its recorded timings, so the demo works even when the CPU is slow.",
        ),
      );
      return;
    }
    // The opening button plays the richest recording: the one with the most findings.
    const best = [...items].sort((a, b) => (b.findings_count || 0) - (a.findings_count || 0))[0];
    demoBtn.disabled = false;
    demoBtn.addEventListener("click", () => {
      selectTab("replays");
      panel.querySelector(`[data-replay="${CSS.escape(best.name)}"]`)?.click();
      speedButtons["4"].click();
      runBtn.click();
    });
    const list = h("ul", { class: "choice-list" });
    for (const rp of items) {
      const title = rp.meta?.title || rp.meta?.scenario || rp.name;
      const btn = choiceButton({
        title,
        story: `${rp.meta?.story ? `${rp.meta.story} ` : ""}${plural(rp.findings_count, "finding")}, impact ${rp.impact_score ?? "—"}${rp.has_trace ? "" : " · no trace recorded"}`,
        meta: rp.name,
        aside: rp.verdict ? verdictChip(rp.verdict) : null,
        onPick: () => setSelection({ source: "replay", id: rp.name, label: `replay ${rp.name}`, title }),
      });
      btn.dataset.replay = rp.name;
      list.append(h("li", {}, btn));
    }
    panel.append(list);
  }

  // ----- Custom -----
  function renderCustom() {
    const panel = clear(tabPanels.custom);
    const field = (id, label, hintText, placeholder) => {
      const input = h("input", { type: "text", id, placeholder, autocomplete: "off", spellcheck: "false" });
      const err = h("span", { class: "error", id: `${id}-err`, "aria-live": "polite" });
      input.setAttribute("aria-describedby", `${id}-err ${id}-hint`);
      return { input, err, el: h("div", { class: "field" }, h("label", { for: id, text: label }), input, h("span", { class: "hint", id: `${id}-hint`, text: hintText }), err) };
    };
    const repo = field("c-repo", "Repository path", "Absolute path of a local git clone. It must be inside the work directory or a folder passed with prreview serve --allow-root.", "/home/you/prreview-work/…");
    const base = field("c-base", "Base commit", "7 to 40 hexadecimal characters.", "e.g. 7dff276f");
    const head = field("c-head", "Head commit", "7 to 40 hexadecimal characters.", "e.g. bf9b74ff");
    const cfg = field("c-config", "Architecture file (optional)", "architecture.yaml with the layer rules. Without it, AR2 and AR6 are not checked.", "");
    const useBtn = h("button", { class: "btn", type: "button", text: "Use this PR" });
    useBtn.addEventListener("click", () => {
      let ok = true;
      const check = (f, valid, message) => {
        f.err.textContent = valid ? "" : message;
        f.input.setAttribute("aria-invalid", String(!valid));
        ok = ok && valid;
      };
      const r = repo.input.value.trim();
      check(repo, r.startsWith("/") && !r.includes("\u0000"), "Enter an absolute path (it starts with /).");
      check(base, SHA_RE.test(base.input.value.trim()), "Not a commit id: use 7 to 40 hexadecimal characters.");
      check(head, SHA_RE.test(head.input.value.trim()), "Not a commit id: use 7 to 40 hexadecimal characters.");
      const c = cfg.input.value.trim();
      check(cfg, !c || c.startsWith("/"), "Enter an absolute path, or leave it empty.");
      if (!ok) return;
      for (const b of allChoices) b.setAttribute("aria-pressed", "false");
      const name = r.split("/").filter(Boolean).pop() || r;
      setSelection({ source: "custom", id: "custom", label: name, title: name, repo: r, base: base.input.value.trim(), head: head.input.value.trim(), config: c || null });
    });
    panel.append(
      h(
        "div",
        { class: "custom-form" },
        repo.el,
        h("div", { class: "options-grid" }, base.el, head.el),
        cfg.el,
        h("p", { class: "small muted", text: "The server checks the path and commits again; nothing from the repository is executed." }),
        useBtn,
      ),
    );
  }

  // ---------- Options ----------
  const modeButtons = {};
  const modeSeg = h("div", { class: "segmented", role: "group", "aria-label": "Sandbox mode" });
  for (const m of ["docker", "none"]) {
    const b = h("button", { type: "button", "aria-pressed": "false", text: m === "docker" ? "Docker sandbox" : "None (host)" });
    b.addEventListener("click", () => setMode(m));
    modeButtons[m] = b;
    modeSeg.append(b);
  }
  const modeNote = h("p", { class: "small muted" });
  const dockerWarn = h("div", { class: "notice hidden", role: "note" });
  const memoryWarn = h("div", { class: "notice hidden", role: "note" });

  function checkbox(key, label, sub) {
    const input = h("input", { type: "checkbox", id: `opt-${key}` });
    input.checked = Boolean(state.options[key]);
    input.addEventListener("change", () => {
      state.options[key] = input.checked;
      syncOptions();
    });
    const el = h("label", { class: "check", for: `opt-${key}` }, input, h("span", { class: "check-text" }, h("span", { text: label }), sub ? h("small", { text: sub }) : null));
    return { input, el };
  }
  const agentButtons = {};
  const agentSeg = h("div", { class: "segmented", role: "group", "aria-label": "Who decides" });
  for (const [key, label] of [["agents", "Agents decide"], ["rules", "Default rules"]]) {
    const b = h("button", { type: "button", text: label, "aria-pressed": "false" });
    b.addEventListener("click", () => {
      state.options.agents = key === "agents";
      syncOptions();
    });
    agentButtons[key] = b;
    agentSeg.append(b);
  }
  const agentNote = h("p", { class: "small muted" });
  const optLlm = checkbox("llm", "Use the LLM", "writes the texts; never decides the verdict");
  const optExplain = checkbox("explain", "Explain findings", "plain-language explanation per finding");
  const optTriage = checkbox("triage", "Security triage", "can only downgrade a finding, never add one");
  const optSynth = checkbox("synthesize", "Write the summary", "rephrases the verified findings");
  const optVerify = checkbox("verify", "Verifier", "re-checks each finding with a different tool; no LLM");
  const presetBtn = h("button", { class: "btn", type: "button", text: "Tools only" });
  presetBtn.addEventListener("click", () => {
    Object.assign(state.options, { agents: false, llm: false, explain: false, triage: false, synthesize: false, verify: true });
    syncOptions();
    announce("Tools-only preset applied: no LLM, verifier on.");
  });

  function setMode(m) {
    state.options.mode = m;
    for (const [k, b] of Object.entries(modeButtons)) b.setAttribute("aria-pressed", String(k === m));
    modeNote.textContent =
      m === "docker"
        ? "Analysers run in a throw-away container: no network, read-only files, no capabilities."
        : "Analysers run on the host with process safeguards. The report will say NOT SANDBOXED.";
    syncWarnings();
  }

  function syncOptions() {
    for (const [key, opt] of Object.entries({ llm: optLlm, explain: optExplain, triage: optTriage, synthesize: optSynth, verify: optVerify })) {
      opt.input.checked = Boolean(state.options[key]);
    }
    const agents = state.options.agents;
    agentButtons.agents.setAttribute("aria-pressed", String(agents));
    agentButtons.rules.setAttribute("aria-pressed", String(!agents));
    agentNote.textContent = agents
      ? "LLM agents read the code, look for problems and judge them. Code checks every claim and limits every change. If the LLM is not available, the default rules do the review."
      : "Fixed rules find and score the problems. The LLM may only write texts.";
    llmGroup.classList.toggle("hidden", agents);
    for (const opt of [optExplain, optTriage, optSynth]) {
      opt.input.disabled = !state.options.llm;
      opt.el.classList.toggle("disabled", !state.options.llm);
    }
    syncWarnings();
  }

  function syncWarnings() {
    const o = state.options;
    optionsSummary.textContent = `${o.mode === "docker" ? "Docker sandbox" : "no sandbox"}, ${o.agents ? "agents decide" : o.llm ? "default rules with LLM" : "default rules"}`;
    const st = state.status;
    const d = st?.docker;
    const dockerBad = state.options.mode === "docker" && d && (d.status !== "green" || !d.image_present);
    dockerWarn.classList.toggle("hidden", !dockerBad);
    if (dockerBad) {
      clear(dockerWarn).append(
        h("h3", {}, icon("warning"), h("span", { text: "Docker is not ready" })),
        h("p", { text: `${d.detail || "Docker is not reachable"}. The run will fail closed; it never falls back silently. Start Docker Desktop and build the image, or choose None.` }),
      );
    }
    const m = st?.memory;
    const heavy = state.options.agents || state.options.llm || state.options.mode === "docker";
    const memBad = m && m.status === "red" && typeof m.available_mb === "number";
    memoryWarn.classList.toggle("hidden", !memBad);
    if (memBad) {
      clear(memoryWarn).append(
        h("h3", {}, icon("warning"), h("span", { text: "Low memory" })),
        h("p", { text: `${(m.available_mb / 1024).toFixed(1)} GB free. LLM or Docker runs need ${(m.min_required_mb / 1024).toFixed(1)} GB${heavy ? "; the server will refuse this run" : ""}. Stop the model with ollama stop, or use Tools only with sandbox None.` }),
      );
    }
  }

  const replayNote = h("p", { class: "small muted hidden", text: "A replay plays back a recorded run with its recorded timings, so options do not apply" });
  const llmGroup = h("div", { class: "option-group" }, h("span", { class: "label", text: "What the LLM may do" }), optLlm.el, optExplain.el, optTriage.el, optSynth.el);
  const optionsPanel = h(
    "div",
    { class: "options pop hidden", id: "options-panel", role: "group", "aria-label": "Options" },
    h("div", { class: "option-group" }, h("span", { class: "label", text: "Sandbox" }), modeSeg, modeNote, h("div", { class: "btn-row" }, presetBtn, h("span", { class: "small muted", text: "No LLM, verifier on: about 5 to 15 s per PR." }))),
    h("div", { class: "option-group" }, h("span", { class: "label", text: "Who decides" }), agentSeg, agentNote, optVerify.el),
    llmGroup,
  );
  const optionsSummary = h("span", { class: "muted" });
  const optionsBtn = h("button", { class: "btn large", type: "button", "aria-expanded": "false", "aria-controls": "options-panel" }, "Options", optionsSummary);
  function openOptions(open) {
    optionsPanel.classList.toggle("hidden", !open);
    optionsBtn.setAttribute("aria-expanded", String(open));
  }
  optionsBtn.addEventListener("click", () => openOptions(optionsPanel.classList.contains("hidden")));

  // The dock stays at the bottom of the screen while the list scrolls: the run button is never far.
  const dock = h("div", { class: "dock" }, dockerWarn, memoryWarn, optionsPanel, h("div", { class: "run-bar" }, h("div", { class: "dock-pick" }, selSummary, replayNote), speedBox, optionsBtn, runBtn));
  const chooser = h(
    "section",
    { class: "chooser", "aria-label": "Choose a PR" },
    h("div", { class: "chooser-head" }, h("h2", { text: "Choose a pull request" }), tablist),
    ...Object.values(tabPanels),
    dock,
  );
  root.append(stage, resultSlot, chooser);
  stageIdle();

  // ---------- Replay speed control ----------
  const speedButtons = {};
  const speedSeg = h("div", { class: "segmented", role: "group", "aria-label": "Replay speed" });
  for (const sp of SPEEDS) {
    const b = h("button", { type: "button", "aria-pressed": String(sp.key === state.speed), text: sp.label });
    b.addEventListener("click", () => {
      state.speed = sp.key;
      for (const [k, x] of Object.entries(speedButtons)) x.setAttribute("aria-pressed", String(k === sp.key));
    });
    speedButtons[sp.key] = b;
    speedSeg.append(b);
  }
  speedBox.append(h("span", { class: "small muted", text: "Replay speed" }), speedSeg);

  // ---------- Run lifecycle ----------
  function startClock(factor = 1) {
    state.startedAt = performance.now();
    elapsed.textContent = "0:00";
    clearInterval(state.tick);
    state.tick = setInterval(() => {
      const ms = (performance.now() - state.startedAt) * (Number.isFinite(factor) ? factor : 1);
      elapsed.textContent = fmtClock(ms);
    }, 250);
  }
  function stopClock() {
    clearInterval(state.tick);
    state.tick = null;
  }

  function beginRun(title, kind) {
    state.running = true;
    state.kind = kind;
    updateRunButtons();
    openOptions(false);
    clear(resultSlot);
    clear(errorSlot);
    hint.classList.add("hidden");
    agentNow.classList.add("hidden");
    stageRun(title, kind === "replay" ? "Replay of a recorded run" : "Live run");
    pipeline.start();
    window.scrollTo({ top: 0, behavior: scrollMode() });
  }

  function endRun(text, stopped = true) {
    state.running = false;
    state.abort = null;
    state.timers = [];
    state.runId = null;
    stopClock();
    agentNow.classList.add("hidden");
    runState.textContent = text;
    updateRunButtons();
    if (stopped) stageStopped();
  }

  /** The verdict takes the stage; one line per serious finding turns red in the bundle that found it. */
  function showResult({ replay = null, title, ...args }) {
    const findings = args.final.findings || [];
    const bundles = ["dependency", "debt", "security"];
    const seen = [0, 0, 0];
    const red = new Map();
    for (const f of findings) {
      if (!["critical", "high", "medium"].includes(f.severity)) continue;
      const g = Math.max(0, bundles.indexOf(f.agent));
      red.set(wave.lineOf(g, seen[g]), STAGE_X[bundles[g]]);
      seen[g] += 1;
    }
    wave.set({ lit: [1, 1, 1], red, rough: Math.min(1, (Number(args.final.impact_score) || 0) / 100) });
    resultSlot.append(resultPanel(args));
    const read = h("button", { class: "btn primary large", type: "button", text: findings.length ? `Read ${findings.length === 1 ? "the finding" : `the ${findings.length} findings`}` : "Read the report", on: { click: () => goTo(resultSlot) } });
    stage.dataset.state = "result";
    clear(stageText).append(verdictBanner(args.final, { title, replay, actions: h("div", { class: "btn-row" }, read, chooseBtn("Review another")) }));
  }

  function showError(title, detail) {
    clear(errorSlot).append(
      h("div", { class: "notice error", role: "alert" }, h("h3", {}, icon("cross"), h("span", { text: title })), h("p", { text: detail })),
    );
  }

  function onStage(ev) {
    if (ev.node === "agent_step") {
      clear(agentNow).append(h("strong", { text: AGENT_NAMES[ev.agent] || "Agent" }), h("span", { class: "mono", text: ev.action || "" }), h("span", { text: ev.thought || ev.result || "" }));
      agentNow.classList.remove("hidden");
      return;
    }
    const res = pipeline.applyStage(ev);
    if (res) announce(`${res.label} ${res.state}${res.seconds !== null ? ` in ${fmtSeconds(res.seconds)}` : ""}`);
  }

  async function runLive() {
    const sel = state.selection;
    const opts = state.options;
    const body = {
      repo: sel.repo,
      base: sel.base,
      head: sel.head,
      options: {
        agents: opts.agents,
        llm: opts.agents || opts.llm,
        explain: opts.agents || (opts.llm && opts.explain),
        triage: opts.agents || (opts.llm && opts.triage),
        synthesize: opts.agents || (opts.llm && opts.synthesize),
        verify: opts.verify,
        mode: opts.mode,
        config: sel.config || null,
      },
    };
    beginRun(sel.title, "live");
    pipeline.setAgents(opts.agents);
    runState.textContent = "Submitting";
    const modelCold = body.options.llm && state.status?.gemini?.status !== "green" && !(state.status?.ollama?.loaded_models || []).length;
    hint.textContent = "The first LLM call loads the model into memory; this can take about 2 minutes on this laptop.";
    hint.classList.toggle("hidden", !modelCold);
    let meta;
    try {
      meta = await apiPost("/runs", body);
    } catch (err) {
      pipeline.finish("cancelled");
      showError("The server refused the run", err.message);
      endRun("Not started");
      return;
    }
    state.runId = meta.run_id;
    state.abort = new AbortController();
    startClock();
    runState.textContent = "Running";
    announce("Review started.");
    let finalStatus = null;
    try {
      await streamRunEvents(
        meta.run_id,
        (name, data) => {
          if (name === "stage") onStage(data);
          else if (name === "status") {
            runState.textContent = data.status === "queued" ? "Queued" : data.status === "running" ? "Running" : data.status;
            if (data.error && data.status !== "cancelled") showError("Run error", data.error);
          } else if (name === "done") finalStatus = data.status;
        },
        state.abort.signal,
      );
    } catch (err) {
      // Leaving the page aborts the stream on purpose: the run continues on the server, say nothing.
      if (err.name === "AbortError" && state.left) return;
      if (err.name !== "AbortError") showError("Lost the live stream", `${err.message}. The run may still finish; reload the page to see it.`);
    }
    await finishLive(meta.run_id, finalStatus, body, sel);
  }

  async function finishLive(runId, streamedStatus, body, sel) {
    let run;
    try {
      run = await apiGet(`/runs/${encodeURIComponent(runId)}`);
    } catch (err) {
      pipeline.finish("failed");
      showError("Could not read the run result", err.message);
      endRun("Unknown state");
      return;
    }
    const status = run.status || streamedStatus;
    pipeline.finish(status);
    hint.classList.add("hidden");
    if (status === "done" && run.final) {
      endRun(`Done in ${fmtSeconds(run.final.cost?.seconds)}`, false);
      showResult({
        title: sel.title,
        final: run.final,
        stages: pipeline.stageCosts(),
        params: run.params || body,
        agents: run.agents || null,
        fileStem: `review-${runId}`,
        loadMarkdown: () => apiText(`/runs/${encodeURIComponent(runId)}/report.md`),
      });
      announce(`Review done. Verdict ${run.final.verdict}, impact ${run.final.impact_score}.`);
    } else if (status === "cancelled") {
      endRun("Cancelled");
      announce("Review cancelled.");
    } else {
      showError("The review failed", run.error || "No final report was written. See reports/ui/<run id>/ for the logs.");
      endRun("Failed");
      announce("Review failed.");
    }
  }

  async function playReplay() {
    const sel = state.selection;
    let detail;
    try {
      detail = await apiGet(`/replays/${encodeURIComponent(sel.id)}`);
    } catch (err) {
      beginRun(sel.title, "replay");
      pipeline.finish("cancelled");
      showError("Could not load the replay", err.message);
      endRun("Not started");
      return;
    }
    const speed = SPEEDS.find((sp) => sp.key === state.speed) || SPEEDS[0];
    pipeline.setAgents(false);
    beginRun(sel.title, "replay");
    runState.textContent = `Playing at ${speed.label}`;
    announce(`Replay started at ${speed.label}.`);
    const trace = [...(detail.trace || [])].filter((t) => t.node).sort((a, b) => String(a.ts).localeCompare(String(b.ts)));
    const times = trace.map((t) => Date.parse(t.ts));
    const t0 = trace.length ? times[0] - (Number(trace[0].seconds) || 0) * 1000 : 0;
    const finish = () => {
      pipeline.finish("done");
      const final = detail.final;
      if (!final) {
        showError("The replay has no final report", "Only the trace was recorded.");
        endRun("Replay finished");
        return;
      }
      endRun("Replay finished", false);
      showResult({
        title: sel.title,
        final,
        stages: pipeline.stageCosts(),
        params: detail.meta?.params || null,
        fileStem: `replay-${detail.name}`,
        loadMarkdown: null,
        replay: { name: detail.name, recordedAt: recordedOn(detail.meta) },
      });
      announce(`Replay done. Verdict ${final.verdict}.`);
    };
    if (!Number.isFinite(speed.factor) || !trace.length) {
      trace.forEach(onStage);
      elapsed.textContent = fmtClock((times[times.length - 1] || t0) - t0);
      finish();
      return;
    }
    startClock(speed.factor);
    trace.forEach((t, i) => {
      const delay = Math.max(0, (Number.isNaN(times[i]) ? 0 : times[i] - t0) / speed.factor);
      state.timers.push(setTimeout(() => onStage(t), delay));
    });
    const last = Math.max(0, ...times.map((t) => (Number.isNaN(t) ? 0 : t - t0))) / speed.factor;
    state.timers.push(setTimeout(finish, last + 150));
  }

  function stopReplay() {
    for (const t of state.timers) clearTimeout(t);
    state.timers = [];
  }

  runBtn.addEventListener("click", () => {
    if (!state.selection || state.running) return;
    if (state.selection.source === "replay") playReplay();
    else runLive();
  });
  cancelBtn.addEventListener("click", async () => {
    if (state.kind === "replay") {
      stopReplay();
      pipeline.finish("cancelled");
      endRun("Replay stopped");
      return;
    }
    if (!state.runId) return;
    cancelBtn.disabled = true;
    runState.textContent = "Cancelling";
    try {
      await apiPost(`/runs/${encodeURIComponent(state.runId)}/cancel`, {});
    } catch (err) {
      showError("Cancel failed", err.message);
      cancelBtn.disabled = false;
    }
  });

  // ---------- Data loading ----------
  selectTab(params.get("bench") ? "benchmark" : "scenarios");
  for (const key of Object.keys(tabPanels)) tabPanels[key].append(h("p", { class: "empty", text: "Loading…" }));
  renderCustom();
  syncOptions();
  setSelection(null);

  getStatus().then((st) => {
    state.status = st;
    setMode(st?.sandbox_mode === "none" ? "none" : "docker");
  });
  disposers.push(
    onStatus((st) => {
      state.status = st;
      syncWarnings();
    }),
  );

  apiGet("/scenarios")
    .then((data) => {
      renderScenarios(data);
      const bench = renderBenchmark(data.manifest || []);
      const wanted = params.get("bench");
      if (wanted) bench.reveal(wanted);
      const sc = params.get("scenario");
      if (sc) tabPanels.scenarios.querySelector(`[data-scenario="${CSS.escape(sc)}"]`)?.click();
      if (sc) requestAnimationFrame(() => goTo(chooser));
    })
    .catch((err) => {
      for (const k of ["scenarios", "benchmark"]) clear(tabPanels[k]).append(h("p", { class: "empty", text: `Could not load: ${err.message}` }));
    });
  apiGet("/replays")
    .then(renderReplays)
    .catch((err) => clear(tabPanels.replays).append(h("p", { class: "empty", text: `Could not load: ${err.message}` })));

  // Leaving the page stops timers and the live stream (the run itself keeps going on the server).
  return () => {
    state.left = true;
    stopReplay();
    stopClock();
    state.abort?.abort();
    wave.destroy();
    for (const d of disposers) d();
  };
}

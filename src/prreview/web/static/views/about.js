// About page: how the system is built and protected, what data was used, what was cut.

import { apiGetCached } from "../api.js";
import { h, s, clear } from "../components/dom.js";
import { getStatus } from "../components/status.js";

const CONTAINER_FLAGS = [
  "--rm -i --pull=never",
  "--network none",
  "--read-only",
  "--tmpfs /tmp:rw,size=256m,noexec,nosuid",
  "--cap-drop ALL",
  "--security-opt no-new-privileges",
  "--cpus 2 --memory 2g --memory-swap 2g",
  "--pids-limit 256",
  "--user 10001:10001",
  "--label org.prreview.sandbox=1",
  "read-only mounts: /work/base, /work/head",
  "no host variables, no secrets",
];

const HOST_SIDE = [
  "Git ingestion (worktrees for base and head), with path checks and size caps.",
  "The LangGraph orchestration, merge, scoring and verdict.",
  "All LLM calls (Gemini API, or local Ollama as fallback) and the Markdown report.",
  "Code from the analysed repository is parsed, never imported, installed or executed.",
];

const WEB_PROTECTIONS = [
  "Binds to 127.0.0.1 only; a random token is printed at start and required on every API call.",
  "Exact Host header check (against DNS rebinding) and Origin check on every POST (against cross-site requests).",
  "Strict Content-Security-Policy: scripts and styles from this server only, no inline code.",
  "Text from analysed repositories is written with textContent only, so a hostile file name cannot become markup.",
  "One review at a time, in a separate child process that never receives the UI token; request bodies are capped.",
];

function box(x, y, w, label, sub, cls = "") {
  return s(
    "g",
    {},
    s("rect", { x, y, width: w, height: 40, rx: 4, class: ["ad-box", cls] }),
    s("text", { x: x + w / 2, y: y + (sub ? 17 : 24), "text-anchor": "middle", class: "ad-text", text: label }),
    sub ? s("text", { x: x + w / 2, y: y + 31, "text-anchor": "middle", class: "ad-sub", text: sub }) : null,
  );
}

function arrow(x1, y1, x2, y2) {
  return s("path", { d: `M${x1} ${y1} L${x2} ${y2}`, class: "ad-link", "marker-end": "url(#about-ah)" });
}

/** Static drawing of the fixed graph in graph.py. */
function pipelineDiagram() {
  const svg = s("svg", { viewBox: "0 0 900 230", role: "img", "aria-label": "Pipeline: ingest, plan, three analysts in parallel, join, enrich, verify, synthesize" });
  svg.append(
    s("defs", {}, s("marker", { id: "about-ah", viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto" }, s("path", { d: "M0 0L10 5L0 10z", class: "ad-ah" }))),
    s("rect", { x: 196, y: 14, width: 148, height: 176, rx: 6, class: "ad-zone" }),
    s("text", { x: 270, y: 206, "text-anchor": "middle", class: "ad-zone-label", text: "Docker sandbox" }),
    s("rect", { x: 616, y: 70, width: 108, height: 64, rx: 6, class: "ad-zone" }),
    s("text", { x: 670, y: 150, "text-anchor": "middle", class: "ad-zone-label", text: "re-check in sandbox" }),
    box(10, 82, 80, "Ingest", "git worktrees"),
    box(110, 82, 70, "Plan"),
    box(206, 24, 128, "Dependency", "imports, layers"),
    box(206, 82, 128, "Debt", "complexity, tests"),
    box(206, 140, 128, "Security", "Semgrep, secrets"),
    box(364, 82, 70, "Join"),
    box(454, 82, 140, "Enrich", "LLM explain, triage", "llm"),
    box(624, 82, 92, "Verify", "ast, Semgrep"),
    box(736, 82, 154, "Synthesize", "score + verdict by code", "llm"),
    arrow(90, 102, 108, 102),
    arrow(180, 102, 204, 44),
    arrow(180, 102, 204, 102),
    arrow(180, 102, 204, 160),
    arrow(334, 44, 362, 102),
    arrow(334, 102, 362, 102),
    arrow(334, 160, 362, 102),
    arrow(434, 102, 452, 102),
    arrow(594, 102, 622, 102),
    arrow(716, 102, 734, 102),
  );
  return h(
    "div",
    { class: "about-diagram" },
    svg,
    h("p", { class: "small muted", text: "Dashed boxes may call the LLM; it only writes text and can only downgrade a security finding. Everything else is deterministic code." }),
  );
}

export function render(root) {
  const versionSlot = h("dl", { class: "kv" }, h("dt", { text: "Loading" }), h("dd", { text: "…" }));
  const invariantsSlot = h("ol", {}, h("li", { class: "muted", text: "Loading…" }));
  const deferredSlot = h("ul", {}, h("li", { class: "muted", text: "Loading…" }));
  const scopeSlot = h("p", { class: "muted" });

  root.append(
    h(
      "div",
      { class: "page-head" },
      h(
        "div",
        {},
        h("h1", { text: "About" }),
        h("p", { text: "An agent orchestrator that reviews a pull request and reports the architectural regressions it introduces, with machine-checkable evidence for every finding." }),
      ),
    ),
    h("section", { class: "section" }, h("h2", { text: "Pipeline" }), h("p", { class: "lede", text: "A fixed graph written by us (low autonomy). The three analysts run in parallel on the base and the head commit and report only the difference." }), pipelineDiagram()),
    h(
      "div",
      { class: "section about-grid" },
      h("section", { class: "prose" }, h("h2", { text: "Design invariants" }), invariantsSlot, scopeSlot),
      h(
        "section",
        { class: "prose" },
        h("h2", { text: "Data actually used" }),
        h(
          "ul",
          {},
          h("li", { text: "A toy layered repository with 13 branches, built by a deterministic generator, for the demo and the tests." }),
          h("li", { text: "A 48-example benchmark on SWE-bench host repositories (flask, requests, seaborn) plus the toy repository: injected regressions, harmless controls and real gold PRs." }),
          h("li", { text: "Ground truth comes from how each example was created, never from our own detectors." }),
        ),
        h("h2", { class: "section", text: "Not built (deferred or cut)" }),
        deferredSlot,
      ),
    ),
    h(
      "section",
      { class: "section" },
      h("h2", { text: "Security model" }),
      h("p", { class: "lede", text: "The analysed repository is treated as hostile: its code is parsed, never run." }),
      h(
        "div",
        { class: "about-cols" },
        h("div", { class: "prose" }, h("h3", { text: "Analysers run in a throw-away container" }), h("ul", { class: "flag-list" }, ...CONTAINER_FLAGS.map((f) => h("li", { text: f })))),
        h("div", { class: "prose" }, h("h3", { text: "Stays on the host" }), h("ul", {}, ...HOST_SIDE.map((x) => h("li", { text: x })))),
        h("div", { class: "prose" }, h("h3", { text: "This web interface" }), h("ul", {}, ...WEB_PROTECTIONS.map((x) => h("li", { text: x })))),
      ),
    ),
    h("section", { class: "section prose" }, h("h2", { text: "Version" }), versionSlot),
  );

  apiGetCached("/about")
    .then((about) => {
      clear(invariantsSlot).append(...(about.invariants || []).map((t) => h("li", { text: t })));
      clear(deferredSlot).append(...(about.deferred || []).map((t) => h("li", { text: t })));
      scopeSlot.textContent = about.language_scope || "";
    })
    .catch((err) => clear(invariantsSlot).append(h("li", { class: "muted", text: `Could not load: ${err.message}` })));

  getStatus().then((st) => {
    if (!st) return;
    const tags = [st.git?.dev_freeze_tag ? "dev-freeze" : null, st.git?.test_results_final_tag ? "test-results-final" : null].filter(Boolean);
    clear(versionSlot).append(
      h("dt", { text: "Package" }),
      h("dd", { class: "mono", text: st.version || "?" }),
      h("dt", { text: "Commit" }),
      h("dd", { class: "mono", text: String(st.git?.commit || "unknown").slice(0, 12) }),
      h("dt", { text: "Tags present" }),
      h("dd", { class: "mono", text: tags.join(", ") || "none" }),
      h("dt", { text: "Default sandbox" }),
      h("dd", { class: "mono", text: st.sandbox_mode }),
      h("dt", { text: "Models" }),
      h("dd", { class: "mono", text: st.gemini ? `${st.gemini.model} (fallback: ${st.ollama?.configured_small || "?"})` : st.ollama?.configured_small || "?" }),
    );
  });
}

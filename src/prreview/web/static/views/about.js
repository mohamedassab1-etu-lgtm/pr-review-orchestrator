// About page: how the system is built and protected, what data was used, what was cut.

import { apiGetCached } from "../api.js";
import { h, clear } from "../components/dom.js";
import { block, opening, risingLines } from "../components/page.js";
import { NODES, placeOnWave } from "../components/pipeline.js";
import { createWave } from "../components/wave.js";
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

const AGENT_RULES = [
  "Read any Python file of the repository, at most 80 lines at a time, with secrets removed first; search it; look at the import graph.",
  "Choose the next tool themselves, for at most 5 turns each. The supervisor may send one analyst back once.",
  "Report a new problem. It becomes a finding only if code can prove it; otherwise it is shown as an unconfirmed remark.",
  "Move a severity by one level and the verdict by one step, with a reason. A confirmed secret, a critical finding or a serious architecture problem is never softened.",
  "When the Verifier has a doubt, an answer is invalid or no LLM can be reached, the default rules decide.",
];

const WEB_PROTECTIONS = [
  "Binds to 127.0.0.1 only; a random token is printed at start and required on every API call.",
  "Exact Host header check (against DNS rebinding) and Origin check on every POST (against cross-site requests).",
  "Strict Content-Security-Policy: scripts and styles from this server only, no inline code.",
  "Text from analysed repositories is written with textContent only, so a hostile file name cannot become markup.",
  "One review at a time, in a separate child process that never receives the UI token; request bodies are capped.",
];

const STAGE_NOTE = {
  ingest: "git worktrees",
  plan: "fixed graph",
  dependency: "imports, layers",
  debt: "complexity, tests",
  security: "Semgrep, secrets",
  join: "merge findings",
  enrich: "look deeper",
  verify: "re-check",
  synthesize: "verdict by code",
};

/** The fixed graph of graph.py, drawn with the same wave and the same stage places as a live run. */
function pipelineOpening() {
  const wave = createWave({ count: 120, shape: "pipe" });
  const stages = h("ol", { class: "pipeline", "aria-label": "Pipeline stages" }, ...NODES.map((n) => placeOnWave(h("li", { class: "pl-node done" }, h("span", { class: "pl-name", text: n.name === "enrich" ? "Agents" : n.label }), h("span", { class: "pl-meta", text: STAGE_NOTE[n.name] })), n.name)));
  const el = opening({
    wave: [wave.el, stages],
    cls: "stage about-opening",
    left: risingLines("h1", "stage-title", ["Agents investigate.", h("em", { text: "Code sets the limits." })]),
    right: h("p", { text: "An agent orchestrator that reviews a pull request and reports the architectural regressions it introduces, with machine-checkable evidence for every finding." }),
  });
  wave.follow(el);
  el.dataset.state = "result";
  return el;
}

export function render(root) {
  const versionSlot = h("dl", { class: "kv" }, h("dt", { text: "Loading" }), h("dd", { text: "…" }));
  const invariantsSlot = h("ol", { class: "numbered" }, h("li", { class: "muted", text: "Loading…" }));
  const deferredSlot = h("ul", { class: "plain two" }, h("li", { class: "muted", text: "Loading…" }));
  const scopeSlot = h("p", { class: "muted" });

  root.append(
    pipelineOpening(),
    block("Pipeline", null, h("p", { class: "big", text: "The order of the stages is fixed. The three analysts first run their tools in parallel on the base and the head commit; then a supervisor sends LLM agents to look deeper." }), h("p", { text: "The analysts and the re-check run inside the Docker sandbox by default. Every finding needs evidence that code can check." })),
    block("What the agents may do", "Semi-autonomous: they choose, code limits", h("ul", { class: "plain" }, ...AGENT_RULES.map((x) => h("li", { text: x })))),
    block("Design invariants", null, invariantsSlot, scopeSlot),
    block("Data actually used", null, h("ul", { class: "plain" },
      h("li", { text: "A toy layered repository with 13 branches, built by a deterministic generator, for the demo and the tests." }),
      h("li", { text: "A 48-example benchmark on SWE-bench host repositories (flask, requests, seaborn) plus the toy repository: injected regressions, harmless controls and real gold PRs." }),
      h("li", { text: "Ground truth comes from how each example was created, never from our own detectors." }),
    )),
    block("Not built", "Deferred or cut", deferredSlot),
    block("Analysers run in a throw-away container", "The analysed repository is treated as hostile: its code is parsed, never run.", h("ul", { class: "flag-list" }, ...CONTAINER_FLAGS.map((f) => h("li", { text: f })))),
    block("Stays on the host", null, h("ul", { class: "plain" }, ...HOST_SIDE.map((x) => h("li", { text: x })))),
    block("This web interface", null, h("ul", { class: "plain" }, ...WEB_PROTECTIONS.map((x) => h("li", { text: x })))),
    block("Version", null, versionSlot),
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

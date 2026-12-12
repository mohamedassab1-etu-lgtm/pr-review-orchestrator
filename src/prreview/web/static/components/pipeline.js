// Live pipeline diagram driven by SSE "stage" events (or by a replayed trace).
// The backend sends a stage event when a node FINISHES, so "running" is inferred here: a node runs
// once every node it depends on has finished. This mirrors the fixed LangGraph in graph.py.

import { h } from "./dom.js";
import { icon } from "./icons.js";
import { fmtSeconds } from "./format.js";

export const NODES = [
  { name: "ingest", label: "Ingest", deps: [] },
  { name: "plan", label: "Plan", deps: ["ingest"] },
  { name: "dependency", label: "Dependency", deps: ["plan"] },
  { name: "debt", label: "Debt", deps: ["plan"] },
  { name: "security", label: "Security", deps: ["plan"] },
  { name: "join", label: "Join", deps: ["dependency", "debt", "security"] },
  { name: "enrich", label: "Enrich", deps: ["join"] },
  { name: "verify", label: "Verify", deps: ["enrich"] },
  { name: "synthesize", label: "Synthesize", deps: ["verify"] },
];

const FINISHED = new Set(["done", "partial", "skipped"]);
const STATE_ICON = { done: "check", partial: "warning", failed: "cross", skipped: "skip", running: "clock", pending: "dash" };
const STATE_TEXT = { pending: "waiting", running: "running", done: "done", partial: "partial", failed: "failed", skipped: "skipped" };

function stateFromEvent(ev) {
  if (ev.metrics && Number(ev.metrics.skipped) === 1) return "skipped";
  const st = String(ev.status || "").toLowerCase();
  if (st === "ok") return "done";
  if (st === "partial") return "partial";
  if (st === "skipped") return "skipped";
  return "failed";
}

export function createPipeline() {
  const nodes = new Map();
  for (const def of NODES) {
    const glyph = h("span", { class: "pl-glyph" });
    const metaText = h("span");
    const meta = h("span", { class: "pl-meta" }, glyph, metaText);
    const el = h("div", { class: "pl-node pending", role: "listitem" }, h("span", { class: "pl-name", text: def.label }), meta);
    nodes.set(def.name, { def, el, glyph, meta: metaText, state: "pending", seconds: null, tokensIn: 0, tokensOut: 0 });
  }
  const n = (name) => nodes.get(name).el;
  const link = () => h("span", { class: "pl-link", "aria-hidden": "true" });
  const el = h(
    "div",
    { class: "pipeline", role: "list", "aria-label": "Review pipeline" },
    h("div", { class: "pl-col" }, n("ingest")),
    link(),
    h("div", { class: "pl-col" }, n("plan")),
    link(),
    h(
      "div",
      { class: "pl-col pl-lanes" },
      h("span", { class: "pl-group-label", text: "parallel analysts" }),
      n("dependency"),
      n("debt"),
      n("security"),
    ),
    link(),
    h("div", { class: "pl-col" }, n("join")),
    link(),
    h("div", { class: "pl-col" }, n("enrich")),
    link(),
    h("div", { class: "pl-col" }, n("verify")),
    link(),
    h("div", { class: "pl-col" }, n("synthesize")),
  );

  let active = false;

  function paint(node, extra = "") {
    node.el.setAttribute("class", `pl-node ${node.state}`);
    // No icon while waiting: a placeholder glyph would carry no information.
    node.glyph.replaceChildren(...(node.state === "pending" ? [] : [icon(STATE_ICON[node.state])]));
    const text = node.seconds !== null && FINISHED.has(node.state) ? fmtSeconds(node.seconds) : STATE_TEXT[node.state];
    node.meta.textContent = extra || text;
    node.el.setAttribute("aria-label", `${node.def.label}: ${STATE_TEXT[node.state]}${node.seconds !== null ? `, ${fmtSeconds(node.seconds)}` : ""}`);
  }

  function promote() {
    if (!active) return;
    for (const node of nodes.values()) {
      if (node.state !== "pending") continue;
      if (node.def.deps.every((d) => FINISHED.has(nodes.get(d).state))) {
        node.state = "running";
        paint(node);
      }
    }
  }

  function reset() {
    active = false;
    for (const node of nodes.values()) {
      node.state = "pending";
      node.seconds = null;
      node.tokensIn = 0;
      node.tokensOut = 0;
      node.el.removeAttribute("title");
      paint(node);
    }
  }

  reset();
  return {
    el,
    reset,
    start() {
      reset();
      active = true;
      promote();
    },
    /** Apply one trace line {node, status, seconds, tokens_in, tokens_out, error}. Returns the node label. */
    applyStage(ev) {
      const node = nodes.get(ev.node);
      if (!node) return null;
      node.state = stateFromEvent(ev);
      node.seconds = typeof ev.seconds === "number" ? ev.seconds : null;
      node.tokensIn = Number(ev.tokens_in || 0);
      node.tokensOut = Number(ev.tokens_out || 0);
      if (ev.error) node.el.title = String(ev.error);
      paint(node);
      promote();
      return { label: node.def.label, state: node.state, seconds: node.seconds };
    },
    /** Final run status: done, failed or cancelled. Nodes still running are marked accordingly. */
    finish(runStatus) {
      active = false;
      for (const node of nodes.values()) {
        if (node.state !== "running") continue;
        if (runStatus === "failed") {
          node.state = "failed";
          paint(node);
        } else {
          node.state = "pending";
          paint(node, runStatus === "cancelled" ? "cancelled" : "not reported");
        }
      }
    },
    stageCosts() {
      return NODES.map((def) => {
        const node = nodes.get(def.name);
        return { name: def.name, label: def.label, seconds: node.seconds, tokensIn: node.tokensIn, tokensOut: node.tokensOut, state: node.state };
      });
    },
  };
}

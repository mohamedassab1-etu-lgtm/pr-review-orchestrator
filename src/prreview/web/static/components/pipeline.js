// Live pipeline diagram driven by SSE "stage" events (or by a replayed trace).
// The backend sends a stage event when a node FINISHES, so "running" is inferred here: a node runs
// once every node it depends on has finished. This mirrors the fixed LangGraph in graph.py.

import { h } from "./dom.js";
import { icon } from "./icons.js";
import { fmtSeconds } from "./format.js";
import { BUNDLE_GAP, STAGE_X, TRUNK_Y } from "./wave.js";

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

const ANALYSTS = ["dependency", "debt", "security"];

/** Put a stage label at its place on the wave: above the trunk, or above its own bundle. */
export function placeOnWave(el, name) {
  const lane = ANALYSTS.indexOf(name);
  el.style.setProperty("--x", String(STAGE_X[name]));
  el.style.setProperty("--y", String(lane < 0 ? TRUNK_Y : TRUNK_Y + (lane - 1) * BUNDLE_GAP));
  return el;
}

/** @param {(lit: number[]) => void} onLight how far the work got along each of the three bundles */
export function createPipeline(onLight = () => {}) {
  const nodes = new Map();
  for (const def of NODES) {
    const glyph = h("span", { class: "pl-glyph" });
    const metaText = h("span");
    const meta = h("span", { class: "pl-meta" }, glyph, metaText);
    const el = placeOnWave(h("li", { class: "pl-node pending" }, h("span", { class: "pl-name", text: def.label }), meta), def.name);
    nodes.set(def.name, { def, el, glyph, meta: metaText, state: "pending", seconds: null, tokensIn: 0, tokensOut: 0 });
  }
  const el = h("ol", { class: "pipeline", "aria-label": "Review pipeline" }, ...[...nodes.values()].map((x) => x.el));

  /** The light stops at the first stage of each path that has not finished. */
  function shine() {
    onLight(
      ANALYSTS.map((analyst) => {
        for (const name of ["ingest", "plan", analyst, "join", "enrich", "verify", "synthesize"]) if (!FINISHED.has(nodes.get(name).state)) return STAGE_X[name];
        return 1;
      }),
    );
  }

  let active = false;

  function paint(node, extra = "") {
    node.el.setAttribute("class", `pl-node ${node.state}`);
    // No icon while waiting: a placeholder glyph would carry no information.
    node.glyph.replaceChildren(...(node.state === "pending" ? [] : [icon(STATE_ICON[node.state])]));
    const text = node.seconds !== null && FINISHED.has(node.state) ? fmtSeconds(node.seconds) : STATE_TEXT[node.state];
    node.meta.textContent = extra || text;
    shine();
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
    /** In agent mode the stage between Join and Verify is the agents' work, not the explainer. */
    setAgents(on) {
      const node = nodes.get("enrich");
      node.def = { ...node.def, label: on ? "Agents" : "Enrich" };
      node.el.querySelector(".pl-name").textContent = node.def.label;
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
        return { name: def.name, label: node.def.label, seconds: node.seconds, tokensIn: node.tokensIn, tokensOut: node.tokensOut, state: node.state };
      });
    },
  };
}

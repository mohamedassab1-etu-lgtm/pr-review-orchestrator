// Dependency graph drawn from a finding's evidence only (no extra API call, nothing invented).
// Layout is deterministic: cycle modules on a circle; layer findings as horizontal layer rows.
// Edge u -> v means "u imports v" (graph convention of the project).

import { h, s, clear, truncateMiddle } from "./dom.js";
import { categoryCode, categoryLabel } from "./format.js";

const W = 640;
const NODE_W = 178;
const NODE_H = 28;
let markerSeq = 0;

function shortName(mod) {
  const parts = String(mod).split(".");
  return truncateMiddle(parts.length > 2 ? parts.slice(-2).join(".") : String(mod), 26);
}

function key(u, v) {
  return `${u}\u0000${v}`;
}

/** Build {nodes, edges, rows, caption} from a finding, or null when it has no graph evidence. */
export function graphModel(f) {
  for (const ev of f.evidence || []) {
    const d = ev.data || {};
    if (ev.kind === "cycle" && Array.isArray(d.cycle_path) && d.cycle_path.length >= 2) {
      const path = d.cycle_path;
      const nodes = [...new Set(path)];
      const added = new Set((d.added_edges || []).map(([u, v]) => key(u, v)));
      const edges = [];
      for (let i = 0; i < path.length - 1; i += 1) {
        const k = key(path[i], path[i + 1]);
        edges.push({ u: path[i], v: path[i + 1], cls: added.has(k) ? "added" : "cycle" });
      }
      const changed = new Set((d.added_edges || []).map(([u]) => u));
      return { layout: "circle", nodes, edges, changed, caption: `Import cycle through ${nodes.length} modules. The red edge is the import added by this PR; it closes the loop.` };
    }
    if ((ev.kind === "layer_violation" || ev.kind === "layer_bypass") && Array.isArray(d.edge)) {
      const [u, v] = d.edge;
      const [lu, lv] = Array.isArray(d.layers) ? d.layers : [null, null];
      let rows = [];
      if (lu && lv) {
        // layer_violation: a lower layer imports a higher one, so v's layer is drawn above u's.
        // layer_bypass: u is above v and the skipped layers sit between them.
        rows = ev.kind === "layer_violation" ? [lv, lu] : [lu, ...(d.skipped_layers || []), lv];
      }
      const caption =
        ev.kind === "layer_violation"
          ? `${u} (layer "${lu ?? "?"}") now imports ${v} (layer "${lv ?? "?"}"). Imports must point downward; this one points up${d.forbidden_reasons ? ` and breaks: ${d.forbidden_reasons.join("; ")}` : ""}.`
          : `${u} imports ${v} directly and skips ${(d.skipped_layers || []).length} layer(s) in between: ${(d.skipped_layers || []).join(", ") || "?"}.`;
      return { layout: "layers", nodes: [u, v], edges: [{ u, v, cls: "added" }], rows, place: { [u]: lu, [v]: lv }, changed: new Set([u]), caption };
    }
  }
  return null;
}

export function hasGraphEvidence(f) {
  return graphModel(f) !== null;
}

function circlePositions(nodes) {
  if (nodes.length === 2) {
    // Two modules importing each other read best side by side, one arrow above and one below.
    return { pos: { [nodes[0]]: { x: W * 0.24, y: 70 }, [nodes[1]]: { x: W * 0.76, y: 70 } }, height: 140 };
  }
  const r = Math.max(70, nodes.length * 26);
  const cx = W / 2;
  const cy = r + 30;
  // Horizontal radius is wider (labels are wide) but clamped so boxes never leave the canvas.
  const rx = Math.min(r * 1.35, W / 2 - NODE_W / 2 - 6);
  const pos = {};
  nodes.forEach((n, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / nodes.length;
    pos[n] = { x: cx + rx * Math.cos(a), y: cy + r * Math.sin(a) };
  });
  return { pos, height: 2 * r + 60 };
}

function layerPositions(model) {
  const pos = {};
  const rowH = 64;
  const rows = model.rows.length ? model.rows : [null];
  const rowY = (name) => 26 + Math.max(0, rows.indexOf(name)) * rowH + rowH / 2;
  const [u, v] = model.nodes;
  if (model.rows.length) {
    pos[u] = { x: W * 0.36, y: rowY(model.place[u]) };
    pos[v] = { x: W * 0.66, y: rowY(model.place[v]) };
  } else {
    pos[u] = { x: W * 0.28, y: 60 };
    pos[v] = { x: W * 0.72, y: 60 };
  }
  return { pos, rows, rowY, rowH, height: model.rows.length ? rows.length * rowH + 36 : 120 };
}

/** Point where the line from a to b leaves the node box centred on a. */
function boxExit(a, b) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const t = Math.min(NODE_W / 2 / Math.abs(dx || 1e-6), NODE_H / 2 / Math.abs(dy || 1e-6));
  return { x: a.x + dx * Math.min(t, 1), y: a.y + dy * Math.min(t, 1) };
}

function edgePath(pa, pb, bend) {
  const p1 = boxExit(pa, pb);
  const p2 = boxExit(pb, pa);
  if (!bend) return `M${p1.x.toFixed(1)} ${p1.y.toFixed(1)} L${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  const mx = (p1.x + p2.x) / 2;
  const my = (p1.y + p2.y) / 2;
  const nx = -(p2.y - p1.y) * bend;
  const ny = (p2.x - p1.x) * bend;
  return `M${p1.x.toFixed(1)} ${p1.y.toFixed(1)} Q${(mx + nx).toFixed(1)} ${(my + ny).toFixed(1)} ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
}

function drawSvg(model) {
  const id = `m${(markerSeq += 1)}`;
  const isCircle = model.layout === "circle";
  const geo = isCircle ? circlePositions(model.nodes) : layerPositions(model);
  const svg = s("svg", { viewBox: `0 0 ${W} ${geo.height}`, role: "img", "aria-label": model.caption });
  const defs = s("defs");
  for (const cls of ["plain", "cycle", "added"]) {
    defs.append(
      s(
        "marker",
        { id: `${id}-${cls}`, viewBox: "0 0 10 10", refX: "9", refY: "5", markerWidth: "7", markerHeight: "7", orient: "auto-start-reverse" },
        s("path", { d: "M0 0L10 5L0 10z", class: ["ah", cls] }),
      ),
    );
  }
  svg.append(defs);

  if (!isCircle && model.rows.length) {
    for (const name of geo.rows) {
      const y = geo.rowY(name) - geo.rowH / 2 + 4;
      svg.append(
        s(
          "g",
          { class: "gl" },
          s("rect", { x: 0, y, width: W, height: geo.rowH - 8, rx: 4 }),
          s("text", { x: 10, y: y + 16, text: `layer: ${name}` }),
        ),
      );
    }
  }
  for (const e of model.edges) {
    const bend = isCircle ? (model.nodes.length === 2 ? 0.22 : 0.18) : 0;
    svg.append(
      s(
        "path",
        { d: edgePath(geo.pos[e.u], geo.pos[e.v], bend), class: ["ge", e.cls], "marker-end": `url(#${id}-${e.cls})` },
        s("title", { text: `${e.u} imports ${e.v}${e.cls === "added" ? " (added by this PR)" : ""}` }),
      ),
    );
  }
  for (const n of model.nodes) {
    const p = geo.pos[n];
    svg.append(
      s(
        "g",
        { class: ["gn", model.changed.has(n) ? "changed" : ""] },
        s("title", { text: n }),
        s("rect", { x: p.x - NODE_W / 2, y: p.y - NODE_H / 2, width: NODE_W, height: NODE_H, rx: 4 }),
        s("text", { x: p.x, y: p.y + 4, "text-anchor": "middle", text: shortName(n) }),
      ),
    );
  }
  return svg;
}

function legend(model) {
  return h(
    "div",
    { class: "graph-legend" },
    h("span", {}, h("i", { class: "added" }), "import added by the PR"),
    model.layout === "circle" ? h("span", {}, h("i", { class: "cycle" }), "existing import on the cycle") : null,
    h("span", {}, "bold box: module changed by the PR"),
    h("span", {}, "hover a box for the full module name"),
  );
}

/**
 * Graph panel for a list of findings. Returns {el, show(findingId)}.
 */
export function dependencyGraph(findings) {
  const candidates = findings.filter(hasGraphEvidence);
  const canvas = h("div", { class: "graph-canvas" });
  const caption = h("p", { class: "graph-caption" });
  const legendSlot = h("div");
  const el = h("div", { class: "graph-wrap" });

  if (!candidates.length) {
    el.append(
      h(
        "div",
        { class: "empty" },
        h("strong", { text: "No graph evidence in this review" }),
        "Only dependency cycles (AR1) and layer findings (AR2, AR6) carry import edges. Coupling, blast-radius, debt and security findings are measured numbers, shown in their evidence instead.",
      ),
    );
    return { el, show() {} };
  }

  const sel = h("select", { "aria-label": "Finding shown in the graph" });
  for (const f of candidates) {
    sel.append(h("option", { value: f.id, text: `${categoryCode(f.category)} · ${categoryLabel(f.category)} · ${f.location?.path || f.id}` }));
  }
  function show(id) {
    const f = candidates.find((c) => c.id === id) || candidates[0];
    sel.value = f.id;
    const model = graphModel(f);
    clear(canvas).append(drawSvg(model));
    caption.textContent = model.caption;
    clear(legendSlot).append(legend(model));
  }
  sel.addEventListener("change", () => show(sel.value));
  el.append(h("div", { class: "graph-toolbar" }, h("span", { class: "small muted", text: "Showing" }), sel), canvas, caption, legendSlot);
  show(candidates[0].id);
  return {
    el,
    show(id) {
      show(id);
      el.scrollIntoView({ behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth", block: "nearest" });
    },
  };
}

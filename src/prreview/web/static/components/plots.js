// Small charts built with HTML boxes, so their text keeps the page's size at every width.

import { h } from "./dom.js";
import { reveal, stagger } from "./motion.js";

/**
 * Points with their 95% interval on one shared axis.
 * @param {Array<{label: string, sub?: string, value: number, low?: number, high?: number, text: string, note?: string, lead?: boolean}>} rows
 * @param {{min: number, max: number, ticks: number[], zero?: number, label: string}} axis
 */
export function dotPlot(rows, axis) {
  const at = (v) => `${((Math.min(axis.max, Math.max(axis.min, v)) - axis.min) / (axis.max - axis.min)) * 100}%`;
  const track = (...children) => h("div", { class: "dp-track", "aria-hidden": "true" }, ...axis.ticks.map((t) => place(h("i", { class: ["dp-grid", t === axis.zero ? "zero" : ""] }), t)), ...children);
  function place(el, v) {
    el.style.setProperty("left", at(v));
    return el;
  }
  const items = rows.map((r) => {
    const parts = [];
    if (typeof r.low === "number" && typeof r.high === "number") {
      const line = place(h("i", { class: "dp-range" }), r.low);
      line.style.setProperty("right", `calc(100% - ${at(r.high)})`);
      parts.push(line);
    }
    parts.push(place(h("i", { class: "dp-dot" }), r.value));
    return h(
      "li",
      { class: ["dp-row", r.lead ? "lead" : ""] },
      h("div", { class: "dp-label" }, h("span", { text: r.label }), r.sub ? h("small", { text: r.sub }) : null),
      track(...parts),
      h("div", { class: "dp-value" }, h("span", { text: r.text }), r.note ? h("small", { text: r.note }) : null),
    );
  });
  stagger(items);
  return reveal(
    h(
      "figure",
      { class: "dotplot" },
      h("figcaption", { class: "visually-hidden", text: axis.label }),
      h("ul", {}, ...items),
      h("div", { class: "dp-row dp-axis", "aria-hidden": "true" }, h("span"), h("div", { class: "dp-track" }, ...axis.ticks.map((t) => place(h("span", { text: t.toFixed(2) }), t))), h("span")),
    ),
  );
}

/** One small square per counted item. groups: [{n, cls, label}] */
export function units(groups, label) {
  const cells = groups.flatMap((g) => Array.from({ length: Number(g.n) || 0 }, () => h("i", { class: ["unit", g.cls], title: g.label })));
  cells.forEach((c, i) => c.style.setProperty("--i", String(i)));
  return reveal(h("span", { class: "units", role: "img", "aria-label": label }, ...cells));
}

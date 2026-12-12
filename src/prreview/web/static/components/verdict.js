// Verdict banner (icon + text + colour, never colour alone) and the 0-100 impact gauge.
// Both numbers come from the backend: verdict and impact score are computed by code (invariant 4).

import { h, s } from "./dom.js";
import { icon } from "./icons.js";
import { verdictInfo, fmtDate } from "./format.js";

const R = 62;
const CX = 80;
const CY = 78;
const ARC_LENGTH = Math.PI * R;

/** Semi-circle gauge. The filled share of the arc equals score / 100. */
export function impactGauge(score) {
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  const arc = `M${CX - R} ${CY} A${R} ${R} 0 0 1 ${CX + R} ${CY}`;
  return h(
    "div",
    { class: "gauge" },
    s(
      "svg",
      { viewBox: "0 0 160 100", role: "img", "aria-label": `Impact score ${value} out of 100` },
      s("path", { d: arc, class: "g-track", fill: "none", "stroke-width": "12" }),
      s("path", {
        d: arc,
        class: "g-fill",
        fill: "none",
        "stroke-width": "12",
        "stroke-dasharray": `${((value / 100) * ARC_LENGTH).toFixed(2)} ${ARC_LENGTH.toFixed(2)}`,
      }),
      s("text", { x: CX, y: CY - 10, "text-anchor": "middle", class: "g-value", text: String(value) }),
      s("text", { x: CX, y: CY + 6, "text-anchor": "middle", class: "g-label", text: "impact / 100" }),
      s("text", { x: CX - R, y: CY + 18, "text-anchor": "middle", class: "g-tick", text: "0" }),
      s("text", { x: CX + R, y: CY + 18, "text-anchor": "middle", class: "g-tick", text: "100" }),
    ),
  );
}

/**
 * @param {object} final FinalReview JSON
 * @param {{replay?: {name: string, recordedAt?: string}}} opts
 */
export function verdictBanner(final, opts = {}) {
  const info = verdictInfo(final.verdict);
  const kicker = opts.replay
    ? h("div", { class: "verdict-kicker replay", text: `REPLAY of a recorded run · ${opts.replay.name}${opts.replay.recordedAt ? ` · recorded ${fmtDate(opts.replay.recordedAt)}` : ""}` })
    : h("div", { class: "verdict-kicker", text: "Verdict (computed by code)" });
  return h(
    "section",
    { class: ["verdict", final.verdict], "aria-label": `Verdict: ${info.label}` },
    h(
      "div",
      {},
      kicker,
      h("div", { class: "verdict-title" }, icon(info.icon), h("span", { text: info.label })),
      h("div", { class: "verdict-meaning", text: info.meaning }),
      final.summary ? h("p", { class: "verdict-summary", text: final.summary }) : null,
    ),
    impactGauge(final.impact_score),
  );
}

/** Small inline verdict marker for lists and tables. */
export function verdictChip(verdict, prefix = "") {
  const info = verdictInfo(verdict);
  return h("span", { class: ["vchip", verdict] }, icon(info.icon), h("span", { text: `${prefix}${info.label}` }));
}

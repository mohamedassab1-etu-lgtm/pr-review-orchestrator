// The verdict, written across the wave (always a word, never colour alone), and the impact score.
// Both numbers come from the backend: verdict and impact score are computed by code (invariant 4).

import { h } from "./dom.js";
import { countUp } from "./motion.js";
import { icon } from "./icons.js";
import { risingLines } from "./page.js";
import { verdictInfo } from "./format.js";

/** The impact score, 0 to 100. */
function impactFigure(score) {
  const value = Math.max(0, Math.min(100, Number(score) || 0));
  return h(
    "div",
    { class: "impact", role: "img", "aria-label": `Impact score ${value} out of 100` },
    countUp(h("span", { class: "impact-value", "aria-hidden": "true" }), value, (v) => String(Math.round(v)), 1300),
    h("span", { class: "impact-unit", "aria-hidden": "true", text: "impact out of 100" }),
  );
}

/**
 * @param {object} final FinalReview JSON
 * @param {{title: string, replay?: {recordedAt?: string}, actions?: Node}} opts
 */
export function verdictBanner(final, opts) {
  const info = verdictInfo(final.verdict);
  const source = opts.replay ? `Replay of a recorded run${opts.replay.recordedAt ? `, ${opts.replay.recordedAt}` : ""}` : "Verdict, computed by code";
  return h(
    "div",
    { class: ["verdict", final.verdict], role: "group", "aria-label": `Verdict: ${info.label}` },
    h("p", { class: "stage-kicker" }, h("strong", { text: opts.title }), h("span", { text: source })),
    risingLines("h1", ["verdict-word", info.label.length > 8 ? "long" : "", /[gpq]/.test(info.label) ? "tail" : ""].join(" "), [info.label]),
    h("div", { class: "verdict-foot" }, h("div", {}, h("p", { class: "verdict-meaning", text: info.meaning }), opts.actions), impactFigure(final.impact_score)),
  );
}

/** Small inline verdict marker for lists and tables. */
export function verdictChip(verdict, prefix = "") {
  const info = verdictInfo(verdict);
  return h("span", { class: ["vchip", verdict] }, icon(info.icon), h("span", { text: `${prefix}${info.label}` }));
}

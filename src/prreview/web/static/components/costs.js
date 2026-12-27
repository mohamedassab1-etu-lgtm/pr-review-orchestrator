// Cost strip: totals from final.cost plus seconds per pipeline stage (from the trace).

import { h } from "./dom.js";
import { reveal, stagger } from "./motion.js";
import { fmtInt, fmtSeconds } from "./format.js";

export function bar(fraction, extraClass = "") {
  const fill = h("div", { class: ["bar-fill", extraClass] });
  fill.style.setProperty("width", `${Math.max(0, Math.min(1, fraction)) * 100}%`);
  return h("div", { class: "bar-track", "aria-hidden": "true" }, fill);
}

export function costStrip(cost, stages) {
  const c = cost || {};
  const totals = h(
    "div",
    { class: "cost-totals" },
    h("span", {}, "Elapsed ", h("b", { text: fmtSeconds(c.seconds) })),
    h("span", {}, "LLM calls ", h("b", { text: fmtInt(c.llm_calls) })),
    h("span", {}, "Tokens ", h("b", { text: `${fmtInt(c.tokens_in)} in / ${fmtInt(c.tokens_out)} out` })),
    h("span", {}, "Verifier ", h("b", { text: `${fmtInt(c.verified_confirmed)} confirmed, ${fmtInt(c.verified_downgraded)} downgraded, ${fmtInt(c.verified_dropped)} dropped` })),
  );
  const timed = stages.filter((st) => typeof st.seconds === "number");
  if (!timed.length) return h("div", {}, totals);
  const max = Math.max(...timed.map((st) => st.seconds), 0.001);
  const rows = h("div", { class: "hbars", role: "group", "aria-label": "Seconds per stage" });
  for (const st of timed) {
    rows.append(
      h("span", { class: "h-label", text: st.label }),
      bar(st.seconds / max, st.tokensIn || st.tokensOut ? "accent" : ""),
      h("span", { class: "h-val", text: fmtSeconds(st.seconds) }),
    );
  }
  stagger(rows.querySelectorAll(".bar-fill"), 9);
  reveal(rows);
  const anyTokens = timed.some((st) => st.tokensIn || st.tokensOut);
  return h(
    "div",
    {},
    totals,
    rows,
    anyTokens ? h("p", { class: "small muted", text: "Bright bars are stages that called the LLM." }) : null,
  );
}

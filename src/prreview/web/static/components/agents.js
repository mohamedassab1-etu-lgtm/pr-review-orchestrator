// What the LLM agents did in one review: who asked for what, which tools they used, what code accepted.
// Every text here comes from the model or from the analysed code, so it is only ever written as text.

import { h } from "./dom.js";
import { icon } from "./icons.js";
import { plural, verdictInfo } from "./format.js";

export const AGENT_NAMES = { supervisor: "Supervisor", dependency: "Dependency analyst", debt: "Debt analyst", security: "Security analyst", check: "Code check" };

const verdictLabel = (v) => verdictInfo(v).label;
const agentName = (key) => AGENT_NAMES[key] || String(key);

const REMARK_TEXT = { confirmed: "Confirmed by code", not_confirmed: "AI remark, not confirmed", duplicate: "Already reported" };

function row(ok, outcome, title, ...details) {
  return h("li", { class: "agent-row" }, h("span", { class: ["mark", ok ? "ok" : "warn"] }, icon(ok ? "check" : "dash"), h("span", { text: outcome })), h("div", {}, h("strong", { text: title }), ...details.filter(Boolean).map((t) => h("p", { text: t }))));
}

function verdictPath(v) {
  if (!v) return null;
  const same = v.final === v.default_rules;
  return h(
    "div",
    { class: "agent-verdict" },
    h("p", { class: "big", text: same ? `Same verdict as the default rules: ${verdictLabel(v.final)}` : `Default rules: ${verdictLabel(v.default_rules)}. With the agents: ${verdictLabel(v.final)}` }),
    v.proposed ? h("p", { class: "muted", text: `The supervisor proposed ${verdictLabel(v.proposed)}${v.accepted ? "." : ":"} ${v.why}` }) : h("p", { class: "muted", text: v.why || "The supervisor gave no verdict; code decided." }),
  );
}

function decisions(log, titles) {
  if (!log.decisions?.length) return null;
  return [
    h("h3", { text: "Severity" }),
    h("ul", { class: "agent-rows" }, ...log.decisions.map((d) => {
      const kept = d.proposed === d.before;
      const outcome = kept ? `Kept ${d.after}` : d.accepted ? `${d.before} to ${d.after}` : `Refused, stays ${d.after}`;
      return row(d.accepted, outcome, titles.get(d.finding_id) || d.finding_id, `${agentName(d.agent)}: ${d.why}`);
    })),
  ];
}

function remarks(log) {
  if (!log.remarks?.length) return null;
  return [
    h("h3", { text: "Problems the agents found themselves" }),
    h("p", { class: "muted", text: "Only a problem that code can prove becomes a finding. The others are shown here and count for nothing." }),
    h("ul", { class: "agent-rows" }, ...log.remarks.map((r) => row(r.status === "confirmed", REMARK_TEXT[r.status] || r.status, `${r.subject} in ${r.path}:${r.line}`, r.explanation, `Check: ${r.detail}`))),
  ];
}

function steps(log) {
  if (!log.steps?.length) return null;
  return h(
    "details",
    { class: "agent-steps" },
    h("summary", { text: `Show the ${plural(log.steps.length, "step")}` }),
    h("ol", { class: "numbered" }, ...log.steps.map((st) => h("li", {}, h("strong", { text: `${agentName(st.agent)} ` }), h("span", { class: "mono", text: st.action }), st.thought ? h("p", { text: st.thought }) : null, st.result ? h("p", { class: "muted", text: st.result }) : null))),
  );
}

/** @param {object} log agents.json  @param {Array} findings findings of the final report */
export function agentsPanel(log, findings) {
  const titles = new Map(findings.map((f) => [f.id, f.title]));
  return h(
    "div",
    { class: "agents" },
    verdictPath(log.verdict),
    log.problems?.length ? h("div", { class: "notice", role: "note" }, h("h3", {}, icon("warning"), h("span", { text: "Default rules used where an agent failed" })), h("ul", {}, ...log.problems.map((p) => h("li", { text: p })))) : null,
    decisions(log, titles),
    remarks(log),
    steps(log),
  );
}

// Result panel of a finished review, under the verdict: summary, notices, findings, dependency graph, cost, exports.
// The same function renders a live run and a replay, so the demo looks identical in both modes.

import { h, downloadText } from "./dom.js";
import { block } from "./page.js";
import { icon } from "./icons.js";
import { findingsList } from "./findings.js";
import { dependencyGraph, hasGraphEvidence } from "./depgraph.js";
import { costStrip } from "./costs.js";
import { agentsPanel } from "./agents.js";
import { shortSha } from "./format.js";

const ANALYST_ICON = { ok: "check", partial: "warning", failed: "cross" };

function analystLine(analysts) {
  return h(
    "span",
    {},
    h("span", { class: "label", text: "Analysts" }),
    ...["dependency", "debt", "security"].map((name) => {
      const st = analysts?.[name] || "not run";
      return h("span", { class: ["analyst-status", st] }, icon(ANALYST_ICON[st] || "dash"), h("span", { text: `${name} ${st}` }));
    }),
  );
}

/** Plain information, not a warning: shown next to the run options, not in the notice box. */
const LLM_USED = "LLM used: ";

/** 0: changes how to read the report, 1: something did not work, 2: plain information. */
const noticeWeight = (n) => (/^NOT SANDBOXED/i.test(n) ? 0 : /fail|budget|error|partial/i.test(n) ? 1 : 2);

/** Order notices so the ones that change how to read the report come first. */
function sortNotices(notices) {
  return [...notices].sort((a, b) => noticeWeight(a) - noticeWeight(b));
}

function noticesBox(notices) {
  notices = (notices || []).filter((n) => !n.startsWith(LLM_USED));
  if (!notices.length) return null;
  const calm = notices.every((n) => noticeWeight(n) === 2);
  return h(
    "div",
    {},
    h(
      "div",
      { class: ["notice", calm ? "plain" : ""], role: "note" },
      h("h3", {}, icon("warning"), h("span", { text: "Read before trusting this report" })),
      h(
        "ul",
        {},
        ...sortNotices(notices).map((n) => {
          const m = /^([A-Z][A-Z ]+):\s*(.*)$/.exec(n);
          return m ? h("li", {}, h("strong", { text: `${m[1]}: ` }), m[2]) : h("li", { text: n });
        }),
      ),
    ),
  );
}

async function copyText(text, button) {
  const original = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Copy failed";
  }
  setTimeout(() => {
    button.textContent = original;
  }, 1600);
}

/**
 * @param {object} args
 * @param {object} args.final FinalReview JSON
 * @param {Array} args.stages pipeline.stageCosts()
 * @param {object} [args.params] run params (base, head, options)
 * @param {object} [args.agents] agents.json, in agent mode
 * @param {string} [args.fileStem] name for downloads
 * @param {Function} [args.loadMarkdown] async () => markdown text, or null when unavailable
 */
export function resultPanel({ final, stages, params, agents = null, fileStem = "review", loadMarkdown = null }) {
  const findings = final.findings || [];
  const graph = dependencyGraph(findings);
  const opt = params?.options || {};
  const llmUsed = (final.notices || []).find((n) => n.startsWith(LLM_USED));
  const meta = h(
    "div",
    { class: "result-meta" },
    analystLine(final.analysts),
    params?.base ? h("span", {}, h("span", { class: "label", text: "Range" }), h("span", { class: "mono", text: `${shortSha(params.base)}..${shortSha(params.head)}` })) : null,
    params?.options
      ? h("span", {}, h("span", { class: "label", text: "Options" }), `sandbox ${opt.mode || "default"} · ${agents ? "agents decide" : `default rules · LLM ${opt.llm ? "on" : "off"}`} · verify ${opt.verify ? "on" : "off"}`)
      : null,
    llmUsed ? h("span", {}, h("span", { class: "label", text: "Model" }), llmUsed.slice(LLM_USED.length)) : null,
  );

  const mdButton = h("button", { class: "btn", type: "button", text: "Download Markdown" });
  const copyButton = h("button", { class: "btn", type: "button", text: "Copy as PR comment" });
  if (!loadMarkdown) {
    for (const b of [mdButton, copyButton]) {
      b.disabled = true;
      b.title = "The Markdown report is not part of a recorded replay";
    }
  } else {
    const withMarkdown = (button, use) => async () => {
      try {
        use(await loadMarkdown());
      } catch {
        const original = button.textContent;
        button.textContent = "Report not available";
        setTimeout(() => {
          button.textContent = original;
        }, 1800);
      }
    };
    mdButton.addEventListener("click", withMarkdown(mdButton, (md) => downloadText(`${fileStem}.md`, md, "text/markdown")));
    copyButton.addEventListener("click", withMarkdown(copyButton, (md) => copyText(md, copyButton)));
  }
  const actions = h(
    "div",
    { class: "result-actions" },
    h("button", {
      class: "btn",
      type: "button",
      text: "Download JSON",
      on: { click: () => downloadText(`${fileStem}.json`, JSON.stringify(final, null, 2), "application/json") },
    }),
    mdButton,
    copyButton,
    h("button", { class: "btn", type: "button", text: "Print / PDF", on: { click: () => window.print() } }),
  );

  const count = `${findings.length} ${findings.length === 1 ? "finding" : "findings"}`;
  const pull = h("div", { class: "result-lead" }, final.summary ? h("p", { class: "verdict-summary", text: final.summary }) : null, meta, noticesBox(final.notices));
  return h(
    "div",
    { class: "result", id: "result", "aria-label": "Review result" },
    pull,
    block(count, "Ranked by risk, as in the Markdown report", findingsList(findings, { hasGraph: hasGraphEvidence, onShowGraph: (id) => graph.show(id) })),
    agents ? block("Agents", "What the LLM agents looked at, and what code accepted or refused", agentsPanel(agents, findings)) : null,
    block("Dependency graph", "Drawn from the findings' evidence only", graph.el),
    block("Cost", "Time and tokens this review used", costStrip(final.cost, stages)),
    h("section", { class: "part export" }, h("div", { class: "part-head" }, h("h2", { text: "Take it with you" }), h("p", { text: "Nothing is posted to GitHub; copying only fills your clipboard" })), actions),
  );
}

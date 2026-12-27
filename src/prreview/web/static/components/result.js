// Result panel of a finished review: verdict, notices, findings, dependency graph, cost, exports.
// The same function renders a live run and a replay, so the demo looks identical in both modes.

import { h, downloadText } from "./dom.js";
import { icon } from "./icons.js";
import { verdictBanner } from "./verdict.js";
import { findingsList } from "./findings.js";
import { dependencyGraph, hasGraphEvidence } from "./depgraph.js";
import { costStrip } from "./costs.js";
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

/** Order notices so the ones that change how to read the report come first. */
function sortNotices(notices) {
  const weight = (n) => (/^NOT SANDBOXED/i.test(n) ? 0 : /fail|budget|error|partial/i.test(n) ? 1 : 2);
  return [...notices].sort((a, b) => weight(a) - weight(b));
}

function noticesBox(notices) {
  notices = (notices || []).filter((n) => !n.startsWith(LLM_USED));
  if (!notices.length) return null;
  return h(
    "div",
    { class: "result-block" },
    h(
      "div",
      { class: "notice", role: "note" },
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
 * @param {string} [args.fileStem] name for downloads
 * @param {Function} [args.loadMarkdown] async () => markdown text, or null when unavailable
 * @param {object} [args.replay] {name, recordedAt}
 */
export function resultPanel({ final, stages, params, fileStem = "review", loadMarkdown = null, replay = null }) {
  const findings = final.findings || [];
  const graph = dependencyGraph(findings);
  const opt = params?.options || {};
  const llmUsed = (final.notices || []).find((n) => n.startsWith(LLM_USED));
  const meta = h(
    "div",
    { class: "result-meta" },
    analystLine(final.analysts),
    h("span", {}, h("span", { class: "label", text: "Findings" }), String(findings.length)),
    params?.base ? h("span", {}, h("span", { class: "label", text: "Range" }), h("span", { class: "mono", text: `${shortSha(params.base)}..${shortSha(params.head)}` })) : null,
    params?.options
      ? h("span", {}, h("span", { class: "label", text: "Options" }), `sandbox ${opt.mode || "default"} · LLM ${opt.llm ? "on" : "off"} · verify ${opt.verify ? "on" : "off"}`)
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
    h("span", { class: "note", text: "Nothing is ever posted to GitHub; copying only fills your clipboard." }),
  );

  return h(
    "section",
    { class: "panel", "aria-label": "Review result" },
    verdictBanner(final, { replay }),
    meta,
    noticesBox(final.notices),
    h(
      "div",
      { class: "result-block" },
      h("h3", {}, h("span", { text: "Findings" }), h("span", { class: "aside", text: "ranked by risk, as in the Markdown report" })),
      findingsList(findings, { hasGraph: hasGraphEvidence, onShowGraph: (id) => graph.show(id) }),
    ),
    h(
      "div",
      { class: "result-block" },
      h("h3", {}, h("span", { text: "Dependency graph" }), h("span", { class: "aside", text: "drawn from the findings' evidence only" })),
      graph.el,
    ),
    h("div", { class: "result-block" }, h("h3", { text: "Cost" }), costStrip(final.cost, stages)),
    actions,
  );
}

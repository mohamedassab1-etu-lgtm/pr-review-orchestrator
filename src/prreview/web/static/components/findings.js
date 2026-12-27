// Findings list, ranked exactly as in final.json / report.md, with severity and category filters.
// Each finding expands to explanation, suggestion, a readable evidence view and the raw JSON.

import { h } from "./dom.js";
import { icon } from "./icons.js";
import { reveal, stagger } from "./motion.js";
import { categoryLabel, categoryCode, SEVERITY_ORDER, fmtNum } from "./format.js";

const EVIDENCE_TITLES = {
  cycle: "Dependency cycle",
  layer_violation: "Layer rule broken",
  layer_bypass: "Layer skipped",
  metric_delta: "Metric change (base → head)",
  rule_match: "Semgrep rule match",
  secret_match: "Secret pattern match",
  tests_touched: "Tests touched by the PR",
  recheck: "Verifier re-check",
  triage_verdict: "LLM triage",
  cluster: "Merged cluster",
  agent_decision: "Agent decision",
  code_check: "Checked by code",
  proposed_by_agent: "Found by an agent",
};

const KEY_LABELS = {
  added_edges: "Added import",
  cycle_path: "Cycle",
  cycle_nodes: "Modules in cycle",
  edge: "Import",
  layers: "Layers (from → to)",
  forbidden_reasons: "Rule",
  layer_gap: "Layers skipped",
  skipped_layers: "Skipped",
  rule_id: "Rule",
  cwe: "CWE",
  message: "Message",
  start_line: "From line",
  end_line: "To line",
  snippet_sha256: "Snippet hash",
  pattern: "Pattern",
  redacted: "Value (redacted)",
  length: "Length",
  sha256_prefix: "Hash prefix",
  changed_source_files: "Source files changed",
  changed_test_files: "Test files changed",
  ratio: "Test / source ratio",
  status: "Result",
  tool: "Re-checked with",
  detail: "Detail",
  previous_severity: "Severity before",
  verdict: "Triage verdict",
  exploit_plausibility: "Exploit plausibility",
  model: "Model",
  agent: "Agent",
  before: "Severity by default rules",
  proposed: "Proposed",
  after: "Severity kept",
  accepted: "Accepted",
  why: "Reason",
  members: "Members",
  module: "Module",
  reasons: "Thresholds crossed",
  new_fanout: "New fan-out",
  new_fanin: "New fan-in",
  edges_changed: "Edges changed",
  instability_head: "Instability (head)",
  instability_delta: "Instability change",
  changed_modules: "Changed modules",
  dependents_count: "Dependent modules",
  total_modules: "Total modules",
  blast_ratio: "Blast ratio",
  base_p90: "Base p90 ratio",
};

function chain(parts) {
  const el = h("span", { class: "path-chain" });
  parts.forEach((p, i) => {
    if (i) el.append(h("span", { class: "arrow", "aria-hidden": "true", text: "→" }));
    el.append(h("span", { text: String(p) }));
  });
  el.setAttribute("aria-label", parts.join(" imports "));
  return el;
}

function valueNode(key, value) {
  if (value === null || value === undefined || value === "") return h("span", { class: "muted", text: "—" });
  if (Array.isArray(value)) {
    if (!value.length) return h("span", { class: "muted", text: "none" });
    if (value.every(Array.isArray)) return h("div", {}, ...value.map((v) => h("div", {}, chain(v))));
    if (["cycle_path", "edge", "layers"].includes(key)) return chain(value);
    return h("span", { class: "mono", text: value.join(", ") });
  }
  if (typeof value === "object") return h("span", { class: "mono", text: JSON.stringify(value) });
  if (typeof value === "number") return h("span", { class: "mono", text: Number.isInteger(value) ? String(value) : fmtNum(value, 4) });
  return h("span", { text: String(value) });
}

function evidenceBlock(ev) {
  const data = ev.data && typeof ev.data === "object" ? ev.data : {};
  const rows = [];
  for (const [key, value] of Object.entries(data)) {
    if (key === "cycle_nodes" && data.cycle_path) continue;
    rows.push(h("dt", { text: KEY_LABELS[key] || key }), h("dd", {}, valueNode(key, value)));
  }
  return h(
    "div",
    { class: "evidence" },
    h(
      "div",
      { class: "evidence-head" },
      h("span", { text: EVIDENCE_TITLES[ev.kind] || ev.kind }),
      h("span", { class: "mono", text: `${ev.tool} · ${ev.kind}` }),
    ),
    rows.length ? h("dl", { class: "kv" }, ...rows) : h("p", { class: "kv muted", text: "No data fields." }),
  );
}

function evidenceOf(f, kind) {
  return (f.evidence || []).find((e) => e.kind === kind);
}

/** Quiet line of text with a small icon: what a later step said about the finding. */
function mark(name, cls, text) {
  return h("span", { class: ["mark", cls] }, icon(name), h("span", { text }));
}

function badges(f) {
  const out = [];
  const verify = evidenceOf(f, "recheck");
  if (verify) {
    const st = verify.data?.status;
    const text = st === "confirmed" ? "verifier: confirmed" : st === "inconclusive" ? "verifier: downgraded" : `verifier: ${st}`;
    out.push(mark(st === "confirmed" ? "check" : "warning", st === "confirmed" ? "ok" : "warn", text));
  }
  const triage = evidenceOf(f, "triage_verdict");
  if (triage) {
    const v = triage.data?.verdict;
    out.push(mark("comment", v === "false_positive" ? "warn" : "", `LLM triage: ${v}`));
  }
  const agent = evidenceOf(f, "agent_decision")?.data;
  if (agent && agent.after !== agent.before) out.push(mark("comment", "", `agent: ${agent.before} to ${agent.after}`));
  if (evidenceOf(f, "proposed_by_agent")) out.push(mark("comment", "", "found by an agent"));
  const cluster = evidenceOf(f, "cluster");
  if (cluster && Array.isArray(cluster.data?.members)) {
    out.push(mark("dash", "", `cluster of ${cluster.data.members.length}`));
  }
  if (f.introduced_by_pr === false) out.push(mark("clock", "", "pre-existing, not scored"));
  return out;
}

function locationText(loc) {
  if (!loc || !loc.path) return "";
  if (loc.start_line && loc.end_line && loc.end_line !== loc.start_line) return `${loc.path}:${loc.start_line}-${loc.end_line}`;
  return loc.start_line ? `${loc.path}:${loc.start_line}` : loc.path;
}

function findingItem(f, rank, opts) {
  const b = badges(f);
  const body = h(
    "div",
    { class: "finding-body" },
    h("h4", { text: "Explanation" }),
    h("p", { text: f.explanation || "No explanation (the LLM explainer was off or skipped)." }),
    f.suggestion ? [h("h4", { text: "Suggestion" }), h("p", { text: f.suggestion })] : null,
    h("h4", { text: `Evidence (${(f.evidence || []).length})` }),
    ...(f.evidence || []).map(evidenceBlock),
    opts.hasGraph(f)
      ? h("p", {}, h("button", { class: "btn link", type: "button", text: "Show in the dependency graph", on: { click: () => opts.onShowGraph(f.id) } }))
      : null,
    h(
      "details",
      { class: "raw" },
      h("summary", { text: "Raw evidence JSON" }),
      h("pre", { class: "json", text: JSON.stringify(f.evidence, null, 2) }),
    ),
    h("p", { class: "finding-id", text: `id ${f.id} · agent ${f.agent}` }),
  );
  return h(
    "li",
    { dataset: { severity: f.severity, category: f.category } },
    h(
      "details",
      { class: "finding" },
      h(
        "summary",
        {},
        h("span", { class: "f-open", "aria-hidden": "true" }, icon("chevron")),
        h("span", { class: "rank", text: String(rank).padStart(2, "0") }),
        h("span", { class: ["sev", f.severity], text: f.severity }),
        h("span", { class: "f-title", text: f.title }),
        h("span", { class: "f-cat", text: `${categoryCode(f.category)} · ${categoryLabel(f.category)}` }),
        h("span", { class: "f-loc", text: locationText(f.location) }),
        h("span", { class: "f-conf", text: `confidence ${fmtNum(f.confidence, 2)}` }),
        b.length ? h("span", { class: "f-badges" }, ...b) : null,
      ),
      body,
    ),
  );
}

function select(label, values, labelOf) {
  const sel = h("select", { "aria-label": label }, h("option", { value: "", text: `All ${label.toLowerCase()}` }));
  for (const v of values) sel.append(h("option", { value: v, text: labelOf(v) }));
  return sel;
}

/**
 * @param {Array} findings ranked findings from final.json
 * @param {{onShowGraph: Function, hasGraph: Function}} opts
 */
export function findingsList(findings, opts) {
  if (!findings.length) {
    return h("div", { class: "empty" }, h("strong", { text: "No findings" }), "The analysers found nothing introduced by this PR.");
  }
  const severities = SEVERITY_ORDER.filter((sv) => findings.some((f) => f.severity === sv));
  const categories = [...new Set(findings.map((f) => f.category))].sort();
  const sevSel = select("Severities", severities, (v) => v);
  const catSel = select("Categories", categories, (v) => `${categoryCode(v)} · ${categoryLabel(v)}`);
  const shown = h("span", { class: "label" });
  const list = h("ol", { class: "findings" }, ...findings.map((f, i) => findingItem(f, i + 1, opts)));

  stagger(list.children);
  reveal(list);

  function applyFilter() {
    let n = 0;
    for (const li of list.children) {
      const ok = (!sevSel.value || li.dataset.severity === sevSel.value) && (!catSel.value || li.dataset.category === catSel.value);
      li.classList.toggle("hidden", !ok);
      if (ok) n += 1;
    }
    shown.textContent = `${n} of ${findings.length} shown`;
  }
  sevSel.addEventListener("change", applyFilter);
  catSel.addEventListener("change", applyFilter);
  applyFilter();
  return h("div", {}, h("div", { class: "filters" }, h("span", { class: "label", text: "Filter" }), sevSel, catSel, shown), list);
}

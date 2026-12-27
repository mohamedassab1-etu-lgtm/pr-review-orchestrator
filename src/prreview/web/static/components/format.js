// Labels and number formatting shared by every view. Pure functions, no DOM.

export const CATEGORY_LABELS = {
  AR1_cycle: "Dependency cycle",
  AR2_layer_violation: "Layer violation",
  AR3_coupling: "Coupling increase",
  AR4_blast_radius: "Blast radius",
  AR5_god_module: "God module",
  AR6_bypass: "Layer bypass",
  AR7_api_break: "Public API break",
  AR8_new_infra_dep: "New infrastructure dependency",
  DEBT_complexity: "Complexity increase",
  DEBT_duplication: "Duplication",
  DEBT_untested: "Untested change",
  DEBT_hotspot: "Hotspot",
  SEC_sast: "Security rule match",
  SEC_dependency: "Vulnerable dependency",
  SEC_secret: "Hard-coded secret",
  ctrl_docstring: "Control: docstring edit",
  ctrl_reformat: "Control: reformat",
  ctrl_rename_var: "Control: rename variable",
  ctrl_same_layer_import: "Control: same-layer import",
  gold_pr: "Real PR (gold)",
};

export function categoryLabel(category) {
  return CATEGORY_LABELS[category] || String(category || "unknown");
}

/** Short code such as "AR1" or "SEC", shown next to the plain label. */
export function categoryCode(category) {
  const str = String(category || "");
  const m = /^(AR\d|DEBT|SEC|ctrl)/.exec(str);
  return m ? m[1] : str === "gold_pr" ? "gold" : str;
}

export const VERDICTS = {
  approve: { label: "Approve", icon: "check", meaning: "No regression introduced by this PR at medium severity or above." },
  comment: { label: "Comment", icon: "comment", meaning: "Mergeable, but the findings below deserve a look first." },
  request_changes: { label: "Request changes", icon: "changes", meaning: "The PR introduces a regression that should be fixed before merge." },
  block: { label: "Block", icon: "block", meaning: "The PR introduces a critical problem; do not merge." },
  // Benchmark label for clean examples: the verdict must stay at approve or comment.
  approve_or_comment: { label: "Approve or comment", icon: "check", meaning: "" },
};

export function verdictInfo(verdict) {
  return VERDICTS[verdict] || { label: String(verdict || "unknown"), icon: "dash", meaning: "" };
}

export const SEVERITY_ORDER = ["critical", "high", "medium", "low", "info"];

export function fmtNum(value, digits = 3) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

export function fmtInt(value) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
  return Math.round(Number(value)).toLocaleString("en-US");
}

/** plural(1, "finding") -> "1 finding", plural(4, "finding") -> "4 findings". */
export function plural(n, word) {
  return `${fmtInt(n)} ${word}${Number(n) === 1 ? "" : "s"}`;
}

export function fmtSeconds(value) {
  if (value === null || value === undefined) return "—";
  const v = Number(value);
  if (v < 0.01) return "<0.01 s";
  if (v < 10) return `${v.toFixed(2)} s`;
  if (v < 120) return `${v.toFixed(1)} s`;
  return `${Math.floor(v / 60)} min ${Math.round(v % 60)} s`;
}

export function fmtClock(ms) {
  const total = Math.max(0, Math.floor(ms / 1000));
  const m = Math.floor(total / 60);
  const sec = String(total % 60).padStart(2, "0");
  return `${m}:${sec}`;
}

/** Format a stored [point, low, high] interval as "[0.880, 1.000]". */
export function fmtInterval(triple, digits = 3) {
  if (!Array.isArray(triple) || triple.length < 3) return "";
  return `[${fmtNum(triple[1], digits)}, ${fmtNum(triple[2], digits)}]`;
}

export function shortSha(sha) {
  return String(sha || "").slice(0, 10);
}

export function fmtDate(iso) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  return d.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

/** Configuration ids used by the evaluation (order matters: it is the table order). */
export const CONFIGS = [
  { key: "b1_tools_only", short: "B1", label: "Tools only", desc: "Deterministic analysers, no LLM, no verifier." },
  { key: "a1_no_verify", short: "A1", label: "No verifier", desc: "B3 without the Verifier." },
  { key: "a2_no_triage", short: "A2", label: "No triage", desc: "B3 without the LLM security triage." },
  { key: "b3_full", short: "B3", label: "Full pipeline", desc: "Analysers + LLM triage + Verifier." },
  { key: "b0_diff_llm", short: "B0", label: "LLM on diff", desc: "Naive baseline: the LLM reads only the diff." },
];

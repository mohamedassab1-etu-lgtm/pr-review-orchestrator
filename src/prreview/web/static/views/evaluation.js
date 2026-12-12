// Evaluation page: committed DEV and TEST results (eval/results/), read-only.

import { apiGetCached } from "../api.js";
import { h, s, clear } from "../components/dom.js";
import { bar } from "../components/costs.js";
import { CONFIGS, categoryLabel, categoryCode, fmtNum, fmtInt, fmtInterval, fmtSeconds } from "../components/format.js";

const SPLIT_TEXT = {
  test: "TEST is the held-out half of the benchmark. Each configuration ran on it once, after the code was frozen at tag dev-freeze. These are the numbers to quote.",
  dev: "DEV is the half used to find bugs and tune the single AR4 threshold. It is shown for comparison only; do not quote it as a result.",
};

function runId(config, split) {
  return `${config}_${split}`;
}

function intervalText(triple) {
  return triple ? `95% CI ${fmtInterval(triple)}` : "no interval stored";
}

/**
 * Headline: micro F1 is THE number of this project, so it leads; the other four sit in a plain list.
 * Design note: no row of equal metric tiles (it reads as a template, and hides which number matters).
 */
function keyFigures(sum) {
  const ci = sum.bootstrap_95ci || {};
  const row = (label, value, note) => [h("dt", { text: label }), h("dd", {}, h("span", { class: "hl-value", text: value }), h("span", { class: "hl-note", text: note }))];
  return h(
    "div",
    { class: "headline" },
    h(
      "div",
      { class: "hl-lead" },
      h("div", { class: "hl-label", text: "Micro F1" }),
      h("div", { class: "hl-big", text: fmtNum(sum.micro?.f1) }),
      h("div", { class: "hl-note", text: intervalText(ci.micro_f1) }),
      h("p", { class: "hl-sentence", text: `Precision ${fmtNum(sum.micro?.precision)}, recall ${fmtNum(sum.micro?.recall)}: ${fmtInt(sum.micro?.tp)} regressions found, ${fmtInt(sum.micro?.fn)} missed, ${fmtInt(sum.micro?.fp)} false alarm(s).` }),
    ),
    h(
      "dl",
      { class: "hl-list" },
      ...row("Macro F1", fmtNum(sum.macro?.f1), "mean over the 6 labeled types"),
      ...row("False positives per clean PR", fmtNum(sum.fp_per_negative, 2), intervalText(ci.fp_per_negative)),
      ...row("Verdict accuracy", fmtNum(sum.verdict_accuracy), intervalText(ci.verdict_accuracy)),
      ...row("Impact-score ROC-AUC", fmtNum(sum.impact_score_auc), "no interval stored"),
    ),
  );
}

function barCell(value) {
  return h("td", {}, h("div", { class: "cell-bar" }, bar(Number(value) || 0), h("span", { class: "v", text: fmtNum(value) })));
}

function configTable(summaries, split) {
  const rows = CONFIGS.filter((c) => summaries[runId(c.key, split)]).map((c) => {
    const sm = summaries[runId(c.key, split)];
    return h(
      "tr",
      { class: c.short === "B3" ? "emph" : "" },
      h("td", {}, `${c.short} · ${c.label}`, h("span", { class: "sub", text: c.desc })),
      h("td", {}, h("div", { class: "cell-bar" }, bar(sm.micro?.f1 || 0), h("span", { class: "v", text: fmtNum(sm.micro?.f1) })), h("span", { class: "ci", text: fmtInterval(sm.bootstrap_95ci?.micro_f1) })),
      h("td", { class: "num", text: fmtNum(sm.macro?.f1) }),
      h("td", { class: "num" }, fmtNum(sm.fp_per_negative, 2), h("span", { class: "sub", text: fmtInterval(sm.bootstrap_95ci?.fp_per_negative, 2) })),
      h("td", { class: "num" }, fmtNum(sm.verdict_accuracy), h("span", { class: "sub", text: fmtInterval(sm.bootstrap_95ci?.verdict_accuracy) })),
      h("td", { class: "num", text: fmtNum(sm.impact_score_auc) }),
    );
  });
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "data" },
      h("caption", { class: "visually-hidden", text: "Configuration comparison" }),
      h("thead", {}, h("tr", {}, ...["Configuration", "Micro F1 (95% CI)", "Macro F1", "FP / clean PR", "Verdict acc.", "AUC"].map((t, i) => h("th", { class: i > 1 ? "num" : "", scope: "col", text: t })))),
      h("tbody", {}, ...rows),
    ),
  );
}

function perTypeTable(sum) {
  const cats = Object.entries(sum.per_category || {});
  const other = sum.other || {};
  const otherCats = Object.entries(other.by_category || {}).map(([k, v]) => `${categoryCode(k)} ×${v}`).join(", ");
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "data" },
      h("caption", { class: "visually-hidden", text: "Per-type results for B3" }),
      h("thead", {}, h("tr", {}, ...["Type", "TP", "FP", "FN", "Precision", "Recall", "F1"].map((t, i) => h("th", { class: i ? "num" : "", scope: "col", text: t })))),
      h(
        "tbody",
        {},
        ...cats.map(([cat, m]) =>
          h(
            "tr",
            {},
            h("td", {}, `${categoryCode(cat)} · ${categoryLabel(cat)}`),
            h("td", { class: "num", text: fmtInt(m.tp) }),
            h("td", { class: "num", text: fmtInt(m.fp) }),
            h("td", { class: "num", text: fmtInt(m.fn) }),
            h("td", { class: "num", text: fmtNum(m.precision) }),
            h("td", { class: "num", text: fmtNum(m.recall) }),
            barCell(m.f1),
          ),
        ),
        h(
          "tr",
          { class: "sep" },
          h("td", {}, "Other (unlabeled types)", h("span", { class: "sub", text: otherCats ? `false positives: ${otherCats}` : "no false positive outside the labeled types" })),
          h("td", { class: "num", text: fmtInt(other.tp) }),
          h("td", { class: "num", text: fmtInt(other.fp) }),
          h("td", { class: "num", text: fmtInt(other.fn) }),
          h("td", { class: "num", text: "—" }),
          h("td", { class: "num", text: "—" }),
          h("td", { class: "num muted", text: "—" }),
        ),
      ),
    ),
  );
}

/** Paired bootstrap differences B3 minus each other configuration, drawn as interval whiskers. */
function whiskers(paired) {
  const rows = CONFIGS.filter((c) => c.short !== "B3")
    .map((c) => ({ c, d: paired[`b3_full_test_minus_${c.key}_test`]?.micro_f1_diff }))
    .filter((r) => Array.isArray(r.d));
  if (!rows.length) return h("p", { class: "muted", text: "No paired comparison stored." });
  const W = 640;
  const L = 170;
  const R = 70;
  const rowH = 34;
  const H = rows.length * rowH + 34;
  const lo = Math.min(-0.25, ...rows.map((r) => r.d[1]));
  const hi = Math.max(1, ...rows.map((r) => r.d[2]));
  const x = (v) => L + ((v - lo) / (hi - lo)) * (W - L - R);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Paired differences in micro F1, B3 minus each configuration, with 95% intervals" });
  svg.append(s("line", { x1: L, x2: W - R, y1: H - 22, y2: H - 22, class: "wk-axis" }));
  for (let t = Math.ceil(lo * 4) / 4; t <= hi + 1e-9; t += 0.25) {
    svg.append(s("text", { x: x(t), y: H - 6, "text-anchor": "middle", class: "wk-tick", text: t.toFixed(2) }));
  }
  svg.append(s("line", { x1: x(0), x2: x(0), y1: 6, y2: H - 22, class: "wk-zero" }));
  rows.forEach(({ c, d }, i) => {
    const y = 20 + i * rowH;
    svg.append(
      s("text", { x: 0, y: y + 4, class: "wk-label", text: `B3 − ${c.short} (${c.label})` }),
      s("line", { x1: x(d[1]), x2: x(d[2]), y1: y, y2: y, class: "wk-line" }),
      s("line", { x1: x(d[1]), x2: x(d[1]), y1: y - 5, y2: y + 5, class: "wk-line" }),
      s("line", { x1: x(d[2]), x2: x(d[2]), y1: y - 5, y2: y + 5, class: "wk-line" }),
      s("circle", { cx: x(d[0]), cy: y, r: 4, class: "wk-dot" }),
      s("text", { x: W - R + 8, y: y + 4, class: "wk-val", text: `${d[0] >= 0 ? "+" : ""}${fmtNum(d[0])}` }),
    );
  });
  return h("div", { class: "whiskers" }, svg);
}

function simpleTable(caption, headers, rows) {
  return h(
    "div",
    { class: "table-wrap" },
    h(
      "table",
      { class: "data" },
      h("caption", { class: "visually-hidden", text: caption }),
      h("thead", {}, h("tr", {}, ...headers.map((t, i) => h("th", { class: i ? "num" : "", scope: "col", text: t })))),
      h("tbody", {}, ...rows.map((cells) => h("tr", {}, ...cells.map((c, i) => (c instanceof Node ? c : h("td", { class: i ? "num" : "", text: c })))))),
    ),
  );
}

function costTable(summaries, split) {
  const rows = CONFIGS.filter((c) => summaries[runId(c.key, split)]).map((c) => {
    const cl = summaries[runId(c.key, split)].cost_latency || {};
    return [`${c.short} · ${c.label}`, fmtSeconds(cl.latency_p50_s), fmtSeconds(cl.latency_p95_s), fmtInt(cl.llm_calls), fmtInt(cl.tokens_in), fmtInt(cl.tokens_out)];
  });
  return simpleTable("Latency and cost per configuration", ["Configuration", "Latency p50", "Latency p95", "LLM calls", "Tokens in", "Tokens out"], rows);
}

function devTestTable(rows) {
  return simpleTable(
    "DEV versus TEST",
    ["Configuration", "Micro F1 DEV", "Micro F1 TEST", "Macro F1 DEV", "Macro F1 TEST", "FP/clean DEV", "FP/clean TEST"],
    rows.map((r) => {
      const c = CONFIGS.find((x) => x.key === r.config);
      return [c ? `${c.short} · ${c.label}` : r.config, fmtNum(r.dev_micro_f1), fmtNum(r.test_micro_f1), fmtNum(r.dev_macro_f1), fmtNum(r.test_macro_f1), fmtNum(r.dev_fp_per_negative, 2), fmtNum(r.test_fp_per_negative, 2)];
    }),
  );
}

const TAMPER_TEXT = {
  a_shift_line_plus_20: "Line number shifted by +20",
  b_wrong_target_edge: "Import edge pointed at the wrong module",
  c_mismatch_semgrep_rule: "Semgrep rule id swapped",
  d_wrong_existing_file: "Finding moved to another existing file",
};

function stressTable(stress) {
  const rows = Object.entries(stress.by_tamper_type || {}).map(([k, v]) => [TAMPER_TEXT[k] || k, fmtInt(v.total), fmtInt(v.contradicted_dropped), fmtInt(v.inconclusive_downgraded), fmtInt(v.wrongly_confirmed), fmtInt(v.a1_no_verify_kept)]);
  const o = stress.overall || {};
  rows.push([h("td", { class: "", text: "All tampered findings" }), fmtInt(o.total), fmtInt(o.contradicted_dropped), fmtInt(o.inconclusive_downgraded), fmtInt(o.wrongly_confirmed), fmtInt(o.a1_no_verify_kept)]);
  const table = simpleTable("Verifier stress test", ["Tampering", "Findings", "Dropped by Verifier", "Downgraded", "Wrongly confirmed", "Kept without Verifier (A1)"], rows);
  table.querySelector("tbody tr:last-child")?.classList.add("emph", "sep");
  return table;
}

function errorDump(details) {
  const wrap = h("div", { class: "errlist" });
  const groups = [
    { key: "false_negatives", label: "False negatives", explain: "a labeled regression the pipeline missed" },
    { key: "false_positives", label: "False positives", explain: "a finding at medium or above that matches no label (untested-change findings excluded)" },
    { key: "verdict_errors", label: "Verdict errors", explain: "the verdict is below the expected minimum" },
  ];
  for (const g of groups) {
    const items = details.errors?.[g.key] || [];
    const list = h("ul");
    for (const it of items) {
      const extra = (it.fp_findings || []).map((f) => `${categoryCode(f.category)} ${f.severity} in ${f.path}`).join("; ");
      list.append(
        h(
          "li",
          {},
          h("a", { href: `#/explorer?id=${encodeURIComponent(it.example_id)}`, class: "mono", text: it.example_id }),
          h("span", { class: "muted", text: ` · ${it.kind || ""} · host ${it.host || "?"}${it.verdict ? ` · verdict ${it.verdict}` : ""}${extra ? ` · ${extra}` : ""}` }),
        ),
      );
    }
    if (!items.length) list.append(h("li", { class: "muted", text: "None." }));
    wrap.append(h("details", { open: items.length > 0 }, h("summary", {}, g.label, h("span", { class: "count", text: `${items.length} · ${g.explain}` })), list));
  }
  return wrap;
}

function howToRead(sum, stressOverall, manifestInfo) {
  const so = stressOverall || {};
  return h(
    "div",
    { class: "section two-col" },
    h(
      "section",
      { class: "reading", "aria-label": "How to read this page" },
      h("h2", { text: "How to read this page" }),
      h(
        "ol",
        { type: "a" },
        h("li", { text: "B1, A1, A2 and B3 are IDENTICAL on every detection metric on this benchmark: the Verifier and the LLM triage did not change detection." }),
        h("li", { text: `The Verifier's value is grounding, shown by the stress test (${fmtInt(so.contradicted_dropped)} of ${fmtInt(so.total)} tampered findings dropped, ${fmtInt(so.wrongly_confirmed)} wrongly confirmed), and the LLM steps' value is readability.` }),
        h("li", {}, "B3's LLM call count reads 0 because its LLM answers came from the cache filled by A1: ", h("span", { class: "muted", text: sum?.cache_note || "(no cache note stored for this split)" })),
        h("li", { text: 'TEST has 24 examples, so the intervals are wide and "no gap between DEV and TEST" means no sign of overfitting, not perfection.' }),
        h("li", { text: "B0 sees only the diff, a naive baseline on a small local model." }),
        h("li", { text: "AR4 has no labeled positives and remains the main source of false positives (1 on TEST)." }),
        h("li", { text: "The evaluation uses SWE-bench only; CodeReviewer and GitHub mining, baseline B2 and ablations A3 to A5 were not run." }),
      ),
      manifestInfo ? h("p", { class: "small muted", text: manifestInfo }) : null,
    ),
    h(
      "section",
      { class: "reading", "aria-label": "Definitions" },
      h("h2", { text: "Words used" }),
      h(
        "dl",
        {},
        h("dt", { text: "Precision" }),
        h("dd", { text: "Of the findings reported, the share that were real." }),
        h("dt", { text: "Recall" }),
        h("dd", { text: "Of the real regressions, the share that were found." }),
        h("dt", { text: "Micro F1" }),
        h("dd", { text: "One F1 score over all findings pooled together." }),
        h("dt", { text: "Macro F1" }),
        h("dd", { text: "The average of the per-type F1 scores; every type counts the same." }),
        h("dt", { text: "FP / clean PR" }),
        h("dd", { text: "False positives per example that should produce no finding." }),
        h("dt", { text: "Verdict accuracy" }),
        h("dd", { text: "Share of examples whose verdict reaches the expected minimum." }),
        h("dt", { text: "ROC-AUC" }),
        h("dd", { text: "How well the impact score ranks regressions above clean PRs (0.5 is chance, 1 is perfect ranking)." }),
        h("dt", { text: "95% CI" }),
        h("dd", { text: "Bootstrap interval over examples (1,000 resamples)." }),
      ),
    ),
  );
}

const LIMITATIONS = [
  "Small benchmark: 24 examples per split, three SWE-bench host repositories plus the toy repository.",
  "Most positives are synthetic injections; only a handful of real gold PRs are included.",
  "Python only; AR5, AR7 and AR8 are deferred and not measured.",
  "One local 7B model on the CPU; results with a larger model may differ.",
  "TEST ran with sandbox mode none; the Docker sandbox was validated by separate Docker tests.",
];

export function render(root) {
  let split = "test";
  const switchBtns = {};
  const seg = h("div", { class: "segmented", role: "group", "aria-label": "Split" });
  for (const [key, label] of [["test", "TEST (reported)"], ["dev", "DEV (used for tuning)"]]) {
    const b = h("button", { type: "button", "aria-pressed": String(key === split), text: label });
    b.addEventListener("click", () => {
      split = key;
      for (const [k, x] of Object.entries(switchBtns)) x.setAttribute("aria-pressed", String(k === key));
      draw();
    });
    switchBtns[key] = b;
    seg.append(b);
  }
  const splitNote = h("p", { class: "split-note" });
  const intro = h("p", { text: "How well the pipeline finds regressions in a benchmark built for this project." });
  const body = h("div", {}, h("p", { class: "muted", text: "Loading results…" }));
  root.append(h("div", { class: "page-head" }, h("div", {}, h("h1", { text: "Evaluation" }), intro), h("span", { class: "spacer" }), seg), splitNote, body);

  let data = null;
  Promise.all([apiGetCached("/eval/summary"), apiGetCached("/eval/stress"), apiGetCached("/eval/manifest?page_size=100")])
    .then(([summary, stress, manifest]) => {
      data = { summary, stress, manifest };
      if (!summary.test_available) {
        split = "dev";
        switchBtns.test.disabled = true;
        switchBtns.test.textContent = "TEST pending";
        switchBtns.dev.setAttribute("aria-pressed", "true");
        switchBtns.test.setAttribute("aria-pressed", "false");
      }
      const items = manifest.items || [];
      const gold = items.filter((x) => x.kind === "gold_pr").length;
      const ctrl = items.filter((x) => String(x.kind).startsWith("ctrl_")).length;
      intro.textContent = `${items.length} examples, split 50/50 into DEV and TEST with seed ${manifest.seed}: ${items.length - gold - ctrl} synthetic injections (into three SWE-bench host repositories and the toy repository), ${ctrl} harmless controls and ${gold} real gold PRs. Ground truth comes from how each example was created, never from our own detectors.`;
      draw();
    })
    .catch((err) => clear(body).append(h("div", { class: "notice error", role: "alert", text: `Could not load the evaluation: ${err.message}` })));

  function draw() {
    if (!data) return;
    splitNote.textContent = SPLIT_TEXT[split];
    const { summary, stress } = data;
    const summaries = split === "test" ? summary.test_summaries || {} : summary.dev_summaries || {};
    const b3 = summaries[runId("b3_full", split)];
    clear(body);
    if (!b3) {
      body.append(h("p", { class: "muted", text: `No ${split.toUpperCase()} results are stored.` }));
      return;
    }
    const errSlot = h("div", {}, h("p", { class: "muted", text: "Loading…" }));
    const errCfg = h("select", { "aria-label": "Configuration for the error list" }, ...CONFIGS.filter((c) => summaries[runId(c.key, split)]).map((c) => h("option", { value: c.key, text: `${c.short} · ${c.label}` })));
    errCfg.value = "b3_full";
    const loadErrors = () =>
      apiGetCached(`/eval/runs/${runId(errCfg.value, split)}`)
        .then((d) => clear(errSlot).append(errorDump(d)))
        .catch((err) => clear(errSlot).append(h("p", { class: "muted", text: `Could not load: ${err.message}` })));
    errCfg.addEventListener("change", loadErrors);
    loadErrors();

    body.append(
      h("section", { class: "section" }, h("h2", { text: "B3, the full pipeline" }), h("p", { class: "lede", text: `${b3.n_examples} examples, ${b3.n_errors} run errors.` }), keyFigures(b3)),
      h(
        "section",
        { class: "section" },
        h("h2", { text: "Configurations compared" }),
        h("p", { class: "lede", text: "Same examples, same code; only the enabled steps differ." }),
        configTable(summaries, split),
      ),
      howToRead(b3, summary.stress_overall, null),
      h(
        "section",
        { class: "section" },
        h("h2", { text: "Per regression type (B3)" }),
        h("p", { class: "lede", text: "Strict matching: a finding is a true positive when its type and file match the label and, for import types, the labeled edge is in its evidence." }),
        perTypeTable(b3),
      ),
      h(
        "section",
        { class: "section" },
        h("h2", { text: "Paired differences in micro F1" }),
        split === "test"
          ? [h("p", { class: "lede", text: "B3 minus each configuration on the same TEST examples (paired bootstrap, 95% interval). An interval that touches zero means no measurable difference." }), whiskers(summary.paired || {})]
          : h("p", { class: "lede", text: "Paired comparisons were computed for TEST only." }),
      ),
      h("section", { class: "section" }, h("h2", { text: "DEV versus TEST" }), h("p", { class: "lede", text: "DEV was used for tuning; similar TEST numbers mean no sign of overfitting." }), devTestTable(summary.dev_vs_test || [])),
      h("section", { class: "section" }, h("h2", { text: "Latency and cost" }), h("p", { class: "lede", text: "Per PR, on a laptop CPU. LLM calls and tokens are totals over the split." }), costTable(summaries, split), b3.cache_note ? h("p", { class: "small muted", text: b3.cache_note }) : null),
      h(
        "section",
        { class: "section" },
        h("h2", { text: "Verifier stress test" }),
        h("p", { class: "lede", text: "Real DEV findings were tampered on purpose. The Verifier re-checks each claim with a different tool; without it (A1) every tampered claim stays in the report." }),
        stressTable(stress),
      ),
      h(
        "section",
        { class: "section" },
        h("div", { class: "page-head" }, h("div", {}, h("h2", { text: "Errors" }), h("p", { text: "Every example the configuration got wrong. Each id opens the benchmark explorer." })), h("span", { class: "spacer" }), errCfg),
        errSlot,
      ),
      h("section", { class: "section reading" }, h("h2", { text: "Limitations" }), h("ul", {}, ...LIMITATIONS.map((t) => h("li", { text: t })))),
    );
  }
}

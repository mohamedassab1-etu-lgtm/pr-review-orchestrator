// Evaluation page: committed DEV and TEST results (eval/results/), read-only.

import { apiGetCached } from "../api.js";
import { h, clear } from "../components/dom.js";
import { countUp } from "../components/motion.js";
import { block, opening } from "../components/page.js";
import { createWave } from "../components/wave.js";
import { dotPlot, units } from "../components/plots.js";
import { CONFIGS, categoryLabel, categoryCode, fmtNum, fmtInt, fmtInterval, fmtSeconds, plural } from "../components/format.js";

const SPLIT_TEXT = {
  test: "TEST is the held-out half of the benchmark. Each configuration ran on it once, after the code was frozen at tag dev-freeze. These are the numbers to quote.",
  dev: "DEV is the half used to find bugs and tune the single AR4 threshold. It is shown for comparison only; do not quote it as a result.",
};

/** One square per regression: found, missed, or reported by mistake. */
function foundUnits(m) {
  return units(
    [
      { n: m.tp, cls: "hit", label: "found" },
      { n: m.fn, cls: "miss", label: "missed" },
      { n: m.fp, cls: "false", label: "false alarm" },
    ],
    `${fmtInt(m.tp)} found, ${fmtInt(m.fn)} missed, ${fmtInt(m.fp)} false alarms`,
  );
}

function runId(config, split) {
  return `${config}_${split}`;
}

function intervalText(triple) {
  return triple ? `95% CI ${fmtInterval(triple)}` : "no interval stored";
}

/**
 * Opening: micro F1 is THE number of this project, so it stands alone at full size.
 * The wave has one line per example of the split; the examples B3 got wrong are red.
 */
function headline(sum, split, wrong) {
  const n = sum.n_examples || 0;
  const wave = createWave({ count: Math.max(1, n), data: true });
  wave.set({ red: wrong.map((_, i) => Math.round(((i + 1) * n) / (wrong.length + 1))) });
  const ci = sum.bootstrap_95ci || {};
  const el = opening({
    wave: wave.el,
    cls: "eval-opening",
    left: [
      h("p", { class: "stage-kicker" }, h("strong", { text: "Micro F1" }), h("span", { text: `Full pipeline (B3) on ${n} ${split === "test" ? "held-out " : ""}pull requests, ${intervalText(ci.micro_f1)}` })),
      countUp(h("div", { class: "giant" }), sum.micro?.f1, (v) => fmtNum(v), 1300),
    ],
    right: [
      h("p", { text: `${plural(sum.micro?.tp, "regression")} found, ${fmtInt(sum.micro?.fn)} missed, ${plural(sum.micro?.fp, "false alarm")}. Precision ${fmtNum(sum.micro?.precision)}, recall ${fmtNum(sum.micro?.recall)}.` }),
      h("p", { class: "muted", text: `Behind: one line per pull request. ${wrong.length ? `Red: ${wrong.length === 1 ? "the one" : `the ${wrong.length}`} with an error.` : "None had an error."}` }),
    ],
  });
  wave.follow(el);
  return el;
}

/** The other four headline metrics, in one plain list. */
function otherFigures(sum) {
  const ci = sum.bootstrap_95ci || {};
  const row = (label, value, note) => [h("dt", { text: label }), h("dd", {}, h("span", { class: "hl-value", text: value }), h("span", { class: "hl-note", text: note }))];
  return h(
    "dl",
    { class: "hl-list" },
    ...row("Macro F1", fmtNum(sum.macro?.f1), "mean over the 6 labeled types"),
    ...row("False positives per clean PR", fmtNum(sum.fp_per_negative, 2), intervalText(ci.fp_per_negative)),
    ...row("Verdict accuracy", fmtNum(sum.verdict_accuracy), intervalText(ci.verdict_accuracy)),
    ...row("Impact-score ROC-AUC", fmtNum(sum.impact_score_auc), "no interval stored"),
  );
}

/** Micro F1 as points with intervals, the other metrics as a table: every number has one place. */
function configComparison(summaries, split) {
  const rows = CONFIGS.filter((c) => summaries[runId(c.key, split)]).map((c) => ({ c, sm: summaries[runId(c.key, split)] }));
  const withCi = (text, ci) => h("td", { class: "num" }, text, h("span", { class: "sub", text: ci }));
  const table = simpleTable(
    "Configuration comparison",
    ["Configuration", "Macro F1", "FP / clean PR", "Verdict accuracy", "ROC-AUC"],
    rows.map(({ c, sm }) => [
      `${c.short} · ${c.label}`,
      fmtNum(sm.macro?.f1),
      withCi(fmtNum(sm.fp_per_negative, 2), fmtInterval(sm.bootstrap_95ci?.fp_per_negative, 2)),
      withCi(fmtNum(sm.verdict_accuracy), fmtInterval(sm.bootstrap_95ci?.verdict_accuracy)),
      fmtNum(sm.impact_score_auc),
    ]),
  );
  table.querySelectorAll("tbody tr").forEach((tr, i) => tr.classList.toggle("emph", rows[i].c.short === "B3"));
  return [
    h("h3", { class: "fig-title", text: "Micro F1 with its 95% interval" }),
    dotPlot(
      rows.map(({ c, sm }) => {
        const ci = sm.bootstrap_95ci?.micro_f1 || [];
        return { label: `${c.short} · ${c.label}`, sub: c.desc, value: sm.micro?.f1 || 0, low: ci[1], high: ci[2], text: fmtNum(sm.micro?.f1), note: fmtInterval(ci), lead: c.short === "B3" };
      }),
      { min: 0, max: 1, ticks: [0, 0.25, 0.5, 0.75, 1], label: "Micro F1 per configuration, 95% intervals" },
    ),
    table,
  ];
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
      h("thead", {}, h("tr", {}, ...["Type", "Regressions", "TP", "FP", "FN", "Precision", "Recall", "F1"].map((t, i) => h("th", { class: i > 1 ? "num" : "", scope: "col", text: t })))),
      h(
        "tbody",
        {},
        ...cats.map(([cat, m]) =>
          h(
            "tr",
            {},
            h("td", {}, `${categoryCode(cat)} · ${categoryLabel(cat)}`),
            h("td", {}, foundUnits(m)),
            h("td", { class: "num", text: fmtInt(m.tp) }),
            h("td", { class: "num", text: fmtInt(m.fp) }),
            h("td", { class: "num", text: fmtInt(m.fn) }),
            h("td", { class: "num", text: fmtNum(m.precision) }),
            h("td", { class: "num", text: fmtNum(m.recall) }),
            h("td", { class: "num", text: fmtNum(m.f1) }),
          ),
        ),
        h(
          "tr",
          { class: "sep" },
          h("td", {}, "Other (unlabeled types)", h("span", { class: "sub", text: otherCats ? `false positives: ${otherCats}` : "no false positive outside the labeled types" })),
          h("td", {}, foundUnits(other)),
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

/** Paired bootstrap differences B3 minus each other configuration. */
function pairedPlot(paired) {
  const rows = CONFIGS.filter((c) => c.short !== "B3")
    .map((c) => ({ c, d: paired[`b3_full_test_minus_${c.key}_test`]?.micro_f1_diff }))
    .filter((r) => Array.isArray(r.d));
  if (!rows.length) return h("p", { class: "muted", text: "No paired comparison stored." });
  const min = Math.floor(Math.min(-0.25, ...rows.map((r) => r.d[1])) * 4) / 4;
  const max = Math.ceil(Math.max(1, ...rows.map((r) => r.d[2])) * 4) / 4;
  const ticks = Array.from({ length: Math.round((max - min) * 4) + 1 }, (_, i) => min + i / 4);
  return dotPlot(
    rows.map(({ c, d }) => ({ label: `B3 − ${c.short}`, sub: c.label, value: d[0], low: d[1], high: d[2], text: `${d[0] >= 0 ? "+" : ""}${fmtNum(d[0])}`, note: fmtInterval(d) })),
    { min, max, ticks, zero: 0, label: "Paired differences in micro F1, B3 minus each configuration, with 95% intervals" },
  );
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

function howToRead(sum, stressOverall) {
  const so = stressOverall || {};
  return [
    block(
      "How to read this page",
      null,
      h(
        "ol",
        { type: "a" },
        h("li", { text: "B1, A1, A2 and B3 are identical on every detection metric on this benchmark: the Verifier and the LLM triage did not change detection." }),
        h("li", { text: `The Verifier's value is grounding, shown by the stress test (${fmtInt(so.contradicted_dropped)} of ${fmtInt(so.total)} tampered findings dropped, ${fmtInt(so.wrongly_confirmed)} wrongly confirmed), and the LLM steps' value is readability.` }),
        h("li", {}, "B3's LLM call count reads 0 because its LLM answers came from the cache filled by A1: ", h("span", { class: "muted", text: sum?.cache_note || "(no cache note stored for this split)" })),
        h("li", { text: 'TEST has 24 examples, so the intervals are wide and "no gap between DEV and TEST" means no sign of overfitting, not perfection.' }),
        h("li", { text: "B0 sees only the diff, a naive baseline on a small local model." }),
        h("li", { text: "AR4 has no labeled positives and remains the main source of false positives (1 on TEST)." }),
        h("li", { text: "The evaluation uses SWE-bench only; CodeReviewer and GitHub mining, baseline B2 and ablations A3 to A5 were not run." }),
      ),
    ),
    block(
      "Words used",
      null,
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
  ];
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
  const splitNote = h("p");
  const intro = h("p", { class: "muted", text: "How well the pipeline finds regressions in a benchmark built for this project." });
  const openingSlot = h("div", { class: "opening-slot" });
  const body = h("div", {}, h("p", { class: "muted", text: "Loading results…" }));
  root.append(h("h1", { class: "visually-hidden", text: "Evaluation" }), openingSlot, h("div", { class: "split-bar" }, seg, h("div", {}, splitNote, intro)), body);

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
    clear(openingSlot);
    if (!b3) {
      body.append(h("p", { class: "muted", text: `No ${split.toUpperCase()} results are stored.` }));
      return;
    }
    // The lines need to know which examples went wrong: read them from the run's own error list.
    const shown = split;
    apiGetCached(`/eval/runs/${runId("b3_full", split)}`)
      .then((d) => [...new Set(["false_negatives", "false_positives", "verdict_errors"].flatMap((k) => (d.errors?.[k] || []).map((e) => e.example_id)))])
      .then((wrong) => {
        if (shown === split) clear(openingSlot).append(headline(b3, split, wrong));
      })
      .catch((err) => clear(openingSlot).append(h("p", { class: "notice error", text: `Could not load the run: ${err.message}` })));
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
      block("The other figures", `B3, the full pipeline: ${b3.n_examples} examples, ${plural(b3.n_errors, "run error")}`, otherFigures(b3)),
      block("Configurations compared", "Same examples, same code; only the enabled steps differ", ...configComparison(summaries, split)),
      ...howToRead(b3, summary.stress_overall),
      block(
        "Per regression type",
        "B3, strict matching: a finding is a true positive when its type and file match the label and, for import types, the labeled edge is in its evidence.",
        h("p", { class: "key" }, h("i", { class: "unit hit" }), "found", h("i", { class: "unit miss" }), "missed", h("i", { class: "unit false" }), "false alarm"),
        perTypeTable(b3),
      ),
      split === "test"
        ? block("Paired differences in micro F1", "B3 minus each configuration on the same TEST examples (paired bootstrap, 95% interval). An interval that touches zero means no measurable difference.", pairedPlot(summary.paired || {}))
        : block("Paired differences in micro F1", null, h("p", { text: "Paired comparisons were computed for TEST only." })),
      block("DEV versus TEST", "DEV was used for tuning; similar TEST numbers mean no sign of overfitting.", devTestTable(summary.dev_vs_test || [])),
      block("Latency and cost", "Per PR, on a laptop CPU. LLM calls and tokens are totals over the split.", costTable(summaries, split), b3.cache_note ? h("p", { class: "small muted", text: b3.cache_note }) : null),
      block("Verifier stress test", "Real DEV findings were tampered on purpose. The Verifier re-checks each claim with a different tool; without it (A1) every tampered claim stays in the report.", stressTable(stress)),
      block("Errors", "Every example the configuration got wrong. Each id opens the benchmark explorer.", errCfg, errSlot),
      block("Limitations", null, h("ul", { class: "plain" }, ...LIMITATIONS.map((x) => h("li", { text: x })))),
    );
  }
}

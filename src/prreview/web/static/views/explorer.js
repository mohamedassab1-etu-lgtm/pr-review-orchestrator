// Benchmark explorer: the 48 examples of the frozen manifest, their labels and per-config outcomes.

import { apiGetCached } from "../api.js";
import { h, clear } from "../components/dom.js";
import { scrollMode } from "../components/motion.js";
import { opening, risingLines } from "../components/page.js";
import { createWave } from "../components/wave.js";
import { verdictChip } from "../components/verdict.js";
import { CONFIGS, categoryLabel, categoryCode, shortSha } from "../components/format.js";

/** "≥ Comment" for regressions; clean examples only need to stay at approve or comment. */
function expectedChip(verdict) {
  if (!verdict) return "—";
  return verdict === "approve_or_comment" ? verdictChip(verdict) : verdictChip(verdict, "≥ ");
}

function countBy(items, keyFn) {
  const m = new Map();
  for (const it of items) m.set(keyFn(it), (m.get(keyFn(it)) || 0) + 1);
  return [...m.entries()].sort((a, b) => b[1] - a[1] || String(a[0]).localeCompare(String(b[0])));
}

/**
 * The whole benchmark in one picture: one line per example, regressions strong, clean examples faint.
 * Pointing at a line names it and a click opens it. This is a shortcut for the mouse; the table below
 * is the keyboard and screen-reader route.
 */
function benchmarkWave(items, intro, onPick) {
  const rank = (x) => (x.kind === "gold_pr" ? 1 : x.kind.startsWith("ctrl_") ? 2 : 0);
  const order = [...items].sort((a, b) => rank(a) - rank(b) || a.kind.localeCompare(b.kind) || a.id.localeCompare(b.id));
  const wave = createWave({ count: order.length, data: true });
  const regressions = order.flatMap((x, i) => (x.category ? [i] : []));
  wave.set({ strong: regressions });
  const idle = `${window.matchMedia("(hover: none)").matches ? "Tap" : "Point at"} a line to see which example it is`;
  const name = h("p", { class: "pointed", text: idle });
  const el = opening({
    wave: wave.el,
    cls: "bench-opening",
    left: [h("p", { class: "stage-kicker" }, h("strong", { text: "Benchmark" }), h("span", { text: "Bright lines contain a regression; faint lines must stay clean" })), risingLines("h1", "stage-title", [`${items.length} pull requests,`, h("em", { text: "each with a known answer" })])],
    right: [name, h("p", { class: "muted", text: intro })],
  });
  let selected = -1;
  let hovered = -1;
  el.addEventListener("pointermove", (e) => {
    hovered = wave.nearest(e);
    el.classList.toggle("pointing", hovered >= 0);
    wave.set({ picked: hovered >= 0 ? hovered : selected });
    const ex = order[hovered >= 0 ? hovered : selected];
    name.textContent = ex ? `${ex.id}, ${categoryLabel(ex.kind).replace(/^Control: /, "control, ")}` : idle;
  });
  el.addEventListener("pointerleave", () => wave.set({ picked: selected }));
  el.addEventListener("click", (e) => {
    hovered = wave.nearest(e);
    if (hovered >= 0) onPick(order[hovered].id);
  });
  return {
    el,
    mark(id) {
      selected = order.findIndex((x) => x.id === id);
      wave.set({ picked: selected });
    },
  };
}

/** Outcome of one example in one evaluation run, from that run's error dump. */
function outcome(example, detail) {
  if (!detail?.errors) return { text: "n/a", cls: "clean" };
  const has = (key) => (detail.errors[key] || []).some((e) => e.example_id === example.id);
  const positive = Boolean(example.category);
  const parts = [];
  if (positive) parts.push(has("false_negatives") ? "FN" : "TP");
  if (has("false_positives")) parts.push("FP");
  if (!parts.length) parts.push("clean");
  const verdictErr = has("verdict_errors");
  return { text: `${parts.join(" + ")}${verdictErr ? " · verdict error" : ""}`, cls: parts.includes("FN") || parts.includes("FP") ? "FN" : parts[0] };
}

export function render(root, params) {
  const body = h("div", {}, h("p", { class: "muted page-message", text: "Loading the manifest…" }));
  root.append(body);

  Promise.all([apiGetCached("/eval/manifest?page_size=100"), apiGetCached("/scenarios").catch(() => ({ manifest: [] }))])
    .then(([manifest, scenarios]) => draw(manifest, scenarios))
    .catch((err) => clear(body).append(h("div", { class: "notice error", role: "alert", text: `Could not load the manifest: ${err.message}` })));

  function draw(manifest, scenarios) {
    const items = manifest.items || [];
    const avail = new Map((scenarios.manifest || []).map((x) => [x.id, x.available]));
    clear(body);
    const bySplit = countBy(items, (x) => x.split).map(([k, n]) => `${n} ${k.toUpperCase()}`).join(" and ");
    const hosts = countBy(items, (x) => x.host_repo).map(([k, n]) => `${k} ${n}`).join(", ");
    const map = benchmarkWave(items, `${bySplit}, split with seed ${manifest.seed}. Hosts: ${hosts}. Each label says how the example was created, so it does not depend on our detectors.`, (id) => {
      select(id);
      detail.scrollIntoView({ behavior: scrollMode(), block: "center" });
    });

    const search = h("input", { type: "search", placeholder: "Search id or file", "aria-label": "Search examples" });
    const mk = (label, values, labelOf) => h("select", { "aria-label": label }, h("option", { value: "", text: `All ${label.toLowerCase()}` }), ...values.map((v) => h("option", { value: v, text: labelOf(v) })));
    const kindSel = mk("Types", manifest.facets?.kinds || [], categoryLabel);
    const splitSel = mk("Splits", manifest.facets?.splits || [], (v) => v.toUpperCase());
    const hostSel = mk("Hosts", manifest.facets?.hosts || [], (v) => v);
    const count = h("span", { class: "small muted" });
    const tbody = h("tbody");
    const detail = h("aside", { class: "detail", "aria-label": "Example detail" }, h("div", { class: "empty" }, h("strong", { text: "No example selected" }), "Choose a row to see its label and how each configuration did."));
    let selectedId = null;

    function fillTable() {
      clear(tbody);
      const q = search.value.trim().toLowerCase();
      const rows = items.filter(
        (x) =>
          (!kindSel.value || x.kind === kindSel.value) &&
          (!splitSel.value || x.split === splitSel.value) &&
          (!hostSel.value || x.host_repo === hostSel.value) &&
          (!q || x.id.toLowerCase().includes(q) || String(x.file || "").toLowerCase().includes(q)),
      );
      for (const ex of rows) {
        const tr = h(
          "tr",
          { class: "clickable", tabindex: "0", "aria-selected": String(ex.id === selectedId), dataset: { id: ex.id } },
          h("td", { class: "mono" }, ex.id, avail.get(ex.id) ? null : h("span", { class: "sub", text: "not on this machine" })),
          h("td", { class: "nowrap", text: categoryLabel(ex.kind).replace(/^Control: /, "Control · ") }),
          h("td", { text: ex.split.toUpperCase() }),
          h("td", { text: ex.host_repo }),
          h("td", { class: "nowrap" }, expectedChip(ex.expected_min_verdict)),
        );
        const pick = () => select(ex.id);
        tr.addEventListener("click", pick);
        tr.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            pick();
          }
        });
        tbody.append(tr);
      }
      if (!rows.length) tbody.append(h("tr", {}, h("td", { colspan: "5", class: "muted", text: "No example matches these filters." })));
      count.textContent = `${rows.length} of ${items.length} examples`;
    }

    function select(id) {
      selectedId = id;
      map.mark(id);
      for (const tr of tbody.querySelectorAll("tr[data-id]")) tr.setAttribute("aria-selected", String(tr.dataset.id === id));
      const ex = items.find((x) => x.id === id);
      if (ex) showDetail(ex);
    }

    function showDetail(ex) {
      const kv = (k, v) => (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length) ? [] : [h("dt", { text: k }), h("dd", { class: Array.isArray(v) || /sha|file/i.test(k) ? "mono" : "", text: Array.isArray(v) ? v.join(" → ") : String(v) })]);
      const outcomes = h("tbody");
      const available = Boolean(avail.get(ex.id));
      const runBtn = h("a", { class: "btn primary", href: `#/review?bench=${encodeURIComponent(ex.id)}`, text: "Run live" });
      if (!available) {
        runBtn.setAttribute("aria-disabled", "true");
        runBtn.removeAttribute("href");
        runBtn.classList.add("disabled");
        runBtn.title = "The host clone or the injected branch is missing on this machine";
      }
      clear(detail).append(
        h("div", { class: "detail-head" }, h("h2", { class: "mono", text: ex.id })),
        h(
          "dl",
          { class: "kv" },
          ...kv("Type", ex.kind === "gold_pr" ? categoryLabel(ex.kind) : `${categoryCode(ex.kind)} · ${categoryLabel(ex.kind)}`),
          ...kv("Split", ex.split.toUpperCase()),
          ...kv("Host", ex.host_repo),
          ...kv("Labeled file", ex.file),
          ...kv("Labeled edge", ex.edge),
          ...kv("Layers", ex.layers),
          ...kv("Template", ex.template_id),
          ...kv("CWE", ex.cwe),
          ...kv("Expected minimum verdict", ex.expected_min_verdict),
          ...kv("Base", shortSha(ex.base_sha)),
          ...kv("Head", shortSha(ex.head_sha)),
          ...kv("Notes", ex.notes),
        ),
        h(
          "div",
          { class: "detail-table" },
          h(
            "table",
            { class: "data" },
            h("caption", { class: "visually-hidden", text: "Outcome per configuration" }),
            h("thead", {}, h("tr", {}, h("th", { scope: "col", text: "Configuration" }), h("th", { scope: "col", text: `Outcome on ${ex.split.toUpperCase()}` }))),
            outcomes,
          ),
        ),
        h(
          "div",
          { class: "detail-run" },
          h("div", { class: "btn-row" }, runBtn, h("span", { class: "small muted", text: available ? "Opens Review with this example selected." : "Not available on this machine." })),
        ),
      );
      for (const c of CONFIGS) {
        const cell = h("td", { class: "outcome clean", text: "loading" });
        outcomes.append(h("tr", {}, h("td", { text: `${c.short} · ${c.label}` }), cell));
        apiGetCached(`/eval/runs/${c.key}_${ex.split}`)
          .then((d) => {
            const o = outcome(ex, d);
            cell.textContent = o.text;
            cell.setAttribute("class", `outcome ${o.cls}`);
          })
          .catch(() => {
            cell.textContent = "not run";
          });
      }
    }

    for (const el of [search, kindSel, splitSel, hostSel]) el.addEventListener("input", fillTable);
    body.append(
      map.el,
      h(
        "div",
        { class: "explorer-layout" },
        h(
          "div",
          {},
          h("div", { class: "table-filters" }, search, kindSel, splitSel, hostSel, count),
          h(
            "div",
            { class: "table-wrap" },
            h(
              "table",
              { class: "data" },
              h("caption", { class: "visually-hidden", text: "Benchmark examples" }),
              h("thead", {}, h("tr", {}, ...["Example", "Type", "Split", "Host", "Expected verdict"].map((t) => h("th", { scope: "col", text: t })))),
              tbody,
            ),
          ),
        ),
        detail,
      ),
    );
    fillTable();
    const wanted = params.get("id");
    if (wanted && items.some((x) => x.id === wanted)) {
      select(wanted);
      tbody.querySelector(`tr[data-id="${CSS.escape(wanted)}"]`)?.scrollIntoView({ block: "center" });
    }
  }
}

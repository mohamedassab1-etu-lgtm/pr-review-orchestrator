// System status pill (header) and a tiny shared store that the Review view also reads.

import { apiGet } from "../api.js";
import { h, clear } from "./dom.js";

const REFRESH_MS = 15000;
const listeners = new Set();
let latest = null;
let pending = null;

export function fetchStatus(refresh = false) {
  pending = apiGet(`/status${refresh ? "?refresh=true" : ""}`)
    .then((data) => {
      latest = data;
      for (const fn of listeners) fn(data);
      return data;
    })
    .catch((err) => {
      if (err.status !== 401) {
        latest = null;
        for (const fn of listeners) fn(null);
      }
      return null;
    });
  return pending;
}

export function getStatus() {
  return latest ? Promise.resolve(latest) : pending || fetchStatus();
}

/** Call fn(status) now (if known) and on every refresh; returns an unsubscribe function. */
export function onStatus(fn) {
  listeners.add(fn);
  if (latest) fn(latest);
  return () => listeners.delete(fn);
}

const RANK = { green: 0, amber: 1, red: 2 };

export function overall(status) {
  if (!status) return "red";
  const mem = status.memory?.status === "unknown" ? "amber" : status.memory?.status;
  // With Gemini as the main model, a stopped Ollama only removes the fallback: amber, not red.
  const ollama = status.gemini?.status === "green" && status.ollama?.status === "red" ? "amber" : status.ollama?.status;
  const parts = [status.docker?.status, status.gemini?.status || "green", ollama, mem];
  return parts.reduce((worst, cur) => ((RANK[cur] ?? 2) > (RANK[worst] ?? 0) ? cur : worst), "green");
}

const OVERALL_TEXT = { green: "System ready", amber: "Check system", red: "System problem" };

function row(statusColour, title, detail) {
  return h(
    "div",
    { class: "status-row" },
    h("span", { class: ["dot", statusColour] }),
    h("span", {}, h("strong", { text: title }), " ", h("span", { class: "muted", text: `(${statusColour})` })),
    h("span", { class: "detail", text: detail }),
  );
}

function popoverRows(st) {
  if (!st) return [row("red", "Server", "The status endpoint did not answer.")];
  const d = st.docker || {};
  const o = st.ollama || {};
  const m = st.memory || {};
  const loaded = (o.loaded_models || []).map((x) => (typeof x === "string" ? x : x.name)).join(", ") || "none";
  return [
    row(d.status, "Docker", d.detail || (d.reachable ? `Docker ${d.version}` : "not reachable")),
    row(
      d.image_present ? "green" : d.reachable ? "amber" : "red",
      "Sandbox image",
      `${d.image || "prreview-sandbox"}: ${d.image_present ? "present" : "missing (build it with prreview sandbox build)"}`,
    ),
    st.gemini ? row(st.gemini.status, "Gemini", `${st.gemini.detail}. Model: ${st.gemini.model}`) : null,
    row(o.status, st.gemini ? "Ollama (fallback)" : "Ollama", `${o.detail || ""}. Model: ${o.configured_small || "?"}; loaded: ${loaded}`),
    row(
      m.status === "unknown" ? "amber" : m.status,
      "Memory",
      typeof m.available_mb === "number"
        ? `${(m.available_mb / 1024).toFixed(1)} GB free of ${(m.total_mb / 1024).toFixed(1)} GB (LLM or Docker runs need ${(m.min_required_mb / 1024).toFixed(1)} GB)`
        : "Free memory could not be read (/proc/meminfo).",
    ),
  ].filter(Boolean);
}

export function mountStatusPill(slot) {
  const label = h("span", { text: "Checking" });
  const dot = h("span", { class: "dot" });
  const pill = h("button", { class: "status-pill", type: "button", "aria-expanded": "false", "aria-controls": "status-popover" }, dot, label);
  const body = h("div");
  const refreshBtn = h("button", { class: "btn link small", type: "button", text: "Refresh" });
  const checked = h("span");
  const pop = h(
    "div",
    { class: "status-popover pop hidden", id: "status-popover", role: "dialog", "aria-label": "System status" },
    body,
    h("div", { class: "status-foot" }, checked, refreshBtn),
  );
  slot.append(pill, pop);

  function setOpen(open) {
    pop.classList.toggle("hidden", !open);
    pill.setAttribute("aria-expanded", String(open));
  }
  pill.addEventListener("click", () => setOpen(pop.classList.contains("hidden")));
  refreshBtn.addEventListener("click", () => fetchStatus(true));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !pop.classList.contains("hidden")) {
      setOpen(false);
      pill.focus();
    }
  });
  document.addEventListener("click", (e) => {
    if (!slot.contains(e.target)) setOpen(false);
  });

  onStatus((st) => {
    const level = overall(st);
    dot.setAttribute("class", `dot ${level}`);
    label.textContent = OVERALL_TEXT[level];
    pill.setAttribute("aria-label", `${OVERALL_TEXT[level]}. Show system status`);
    clear(body).append(...popoverRows(st));
    checked.textContent = st ? `Checked ${new Date(st.checked_at * 1000).toLocaleTimeString("en-GB")}` : "";
  });
  fetchStatus();
  setInterval(() => fetchStatus(), REFRESH_MS);
}

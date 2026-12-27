// Entry point: token, theme, system status, hash router.

import { initToken, onAuthFailed } from "./api.js";
import { h, clear } from "./components/dom.js";
import { icon } from "./components/icons.js";
import { crossFade } from "./components/motion.js";
import { mountStatusPill } from "./components/status.js";
import * as review from "./views/review.js";
import * as evaluation from "./views/evaluation.js";
import * as explorer from "./views/explorer.js";
import * as about from "./views/about.js";

const ROUTES = { review, evaluation, explorer, about };
const TITLES = { review: "Review", evaluation: "Evaluation", explorer: "Benchmark", about: "About" };
const THEME_KEY = "prreview.look";

const main = document.getElementById("main");
let cleanup = null;
let authFailed = false;

function parseHash() {
  const raw = window.location.hash.replace(/^#\/?/, "");
  const [name, query = ""] = raw.split("?");
  return { name: ROUTES[name] ? name : "review", params: new URLSearchParams(query) };
}

function render() {
  if (authFailed) return;
  const { name, params } = parseHash();
  if (typeof cleanup === "function") cleanup();
  cleanup = null;
  clear(main);
  for (const link of document.querySelectorAll(".mainnav a")) {
    if (link.dataset.route === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  document.title = `${TITLES[name]} · PR Review Orchestrator`;
  cleanup = ROUTES[name].render(main, params) || null;
}

function showAuthPage() {
  if (authFailed) return;
  authFailed = true;
  if (typeof cleanup === "function") cleanup();
  clear(main);
  document.getElementById("status-slot")?.replaceChildren();
  main.append(
    h(
      "div",
      { class: "page-message" },
      h("h1", { text: "This page needs the launch link" }),
      h("p", { text: "The local server only answers requests that carry its one-time token." }),
      h("p", {}, "Open the URL printed by ", h("code", { text: "prreview serve" }), " in your terminal. It looks like:"),
      h("pre", { class: "json", text: "http://127.0.0.1:8765/?token=…" }),
      h("p", { class: "muted small", text: "The token is kept only for this browser tab and is removed from the address bar." }),
    ),
  );
}

// ---------- Theme: dark is the design; light (for projectors) is one click away and is remembered ----------

function currentTheme() {
  return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
}

function applyTheme(theme) {
  document.documentElement.setAttribute("data-theme", theme);
  const btn = document.getElementById("theme-toggle");
  const next = theme === "dark" ? "light" : "dark";
  btn.replaceChildren(icon(theme === "dark" ? "sun" : "moon"));
  btn.setAttribute("aria-label", `Switch to ${next} theme`);
  btn.title = `Switch to ${next} theme`;
}

function initTheme() {
  applyTheme(currentTheme());
  document.getElementById("theme-toggle").addEventListener("click", () => {
    const next = currentTheme() === "dark" ? "light" : "dark";
    localStorage.setItem(THEME_KEY, next);
    crossFade(() => applyTheme(next));
  });
}

// Print: open every collapsed section so the PDF contains the full report.
window.addEventListener("beforeprint", () => {
  for (const d of main.querySelectorAll("details")) {
    if (!d.open) {
      d.open = true;
      d.dataset.printOpened = "1";
    }
  }
});
window.addEventListener("afterprint", () => {
  for (const d of main.querySelectorAll("details[data-print-opened]")) {
    d.open = false;
    delete d.dataset.printOpened;
  }
});

initTheme();
onAuthFailed(showAuthPage);
if (!initToken()) {
  showAuthPage();
} else {
  mountStatusPill(document.getElementById("status-slot"));
  // The header is part of the opening screen; it only gets a background once text can pass under it.
  const topbar = document.querySelector(".topbar");
  const onScroll = () => topbar.classList.toggle("solid", window.scrollY > 24);
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
  window.addEventListener("hashchange", () =>
    crossFade(() => {
      render();
      window.scrollTo(0, 0);
    }),
  );
  render();
}

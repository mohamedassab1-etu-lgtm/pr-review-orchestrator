// DOM helpers. Security rule (Phase 7b): text from analysed repositories (file names, module names,
// rule messages) only ever reaches the page through textContent or setAttribute on a safe attribute.
// No HTML string is ever parsed, so a malicious file name cannot become markup or script.

const SVG_NS = "http://www.w3.org/2000/svg";

function applyProps(el, props) {
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") {
      el.setAttribute("class", Array.isArray(value) ? value.filter(Boolean).join(" ") : value);
    } else if (key === "text") {
      el.textContent = String(value);
    } else if (key === "on") {
      for (const [type, handler] of Object.entries(value)) el.addEventListener(type, handler);
    } else if (key === "dataset") {
      for (const [k, v] of Object.entries(value)) el.dataset[k] = String(v);
    } else if (key.startsWith("on")) {
      // Inline handler attributes are forbidden by the CSP and by our own rule.
      throw new Error(`inline handler attribute not allowed: ${key}`);
    } else if (value === true) {
      el.setAttribute(key, "");
    } else {
      el.setAttribute(key, String(value));
    }
  }
}

function appendChildren(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

/** Create an HTML element: h("p", {class: "x"}, "text", otherNode). */
export function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  applyProps(el, props);
  appendChildren(el, children);
  return el;
}

/** Create an SVG element with the same calling convention as h(). */
export function s(tag, props = {}, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  applyProps(el, props);
  appendChildren(el, children);
  return el;
}

/** Remove every child of an element. */
export function clear(el) {
  el.replaceChildren();
  return el;
}

/** Announce a short message to screen readers through the shared live region. */
export function announce(message) {
  const region = document.getElementById("live-region");
  if (!region) return;
  region.append(h("p", { text: message }));
  while (region.childElementCount > 6) region.firstElementChild.remove();
}

/** Trigger a browser download of a text payload (JSON or Markdown). */
export function downloadText(filename, text, mime) {
  const url = URL.createObjectURL(new Blob([text], { type: mime }));
  const link = h("a", { href: url, download: filename, class: "hidden" });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Shorten a long label in the middle, keeping both ends readable. */
export function truncateMiddle(text, max) {
  const str = String(text);
  if (str.length <= max) return str;
  const keep = max - 1;
  const head = Math.ceil(keep / 2);
  return `${str.slice(0, head)}…${str.slice(str.length - (keep - head))}`;
}

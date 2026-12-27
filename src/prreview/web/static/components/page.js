// Page structure shared by the views: a full-width opening with the wave behind it, then plain blocks
// (heading on the left, content on the right). No boxes: space and one hairline separate things.

import { h } from "./dom.js";

/** Text whose lines rise out of a mask, one after the other. */
export function risingLines(tag, cls, lines) {
  return h(
    tag,
    { class: ["rising", cls] },
    ...lines.map((line, i) => {
      const inner = h("span", { class: "rise-in" }, line);
      inner.style.setProperty("--i", String(i));
      return h("span", { class: "rise-line" }, inner);
    }),
  );
}

/** Opening of a page: the wave fills it, the text stands at the bottom. */
export function opening({ wave, left, right = null, cls = "" }) {
  return h("section", { class: ["opening", cls] }, wave, h("div", { class: "opening-text" }, h("div", { class: "opening-left" }, left), right ? h("div", { class: "opening-right" }, right) : null));
}

export function block(title, lede, ...children) {
  return h("section", { class: "part" }, h("div", { class: "part-head" }, h("h2", { text: title }), lede ? h("p", {}, lede) : null), h("div", { class: "part-body" }, ...children));
}

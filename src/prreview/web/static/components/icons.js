// Small line icons drawn with our own SVG code. Design note: icons are used only where they carry
// meaning (verdict, node state, warning, theme); colour is never the only signal.

import { s } from "./dom.js";

const PATHS = {
  check: ["M3.5 8.5l3 3 6-7"],
  cross: ["M4 4l8 8M12 4l-8 8"],
  comment: ["M2.5 3.5h11v7h-6l-3 2.5v-2.5h-2z"],
  changes: ["M8 1.8a6.2 6.2 0 1 0 0 12.4A6.2 6.2 0 0 0 8 1.8z", "M8 4.8v3.8", "M8 11v.3"],
  block: ["M8 1.8a6.2 6.2 0 1 0 0 12.4A6.2 6.2 0 0 0 8 1.8z", "M3.6 3.6l8.8 8.8"],
  warning: ["M8 2.5l6 10.5H2z", "M8 6.5v3", "M8 11.2v.3"],
  dash: ["M4 8h8"],
  chevron: ["M6 4l4 4-4 4"],
  clock: ["M8 2a6 6 0 1 0 0 12A6 6 0 0 0 8 2z", "M8 5v3.3l2.2 1.4"],
  skip: ["M4 4l5 4-5 4z", "M11.5 4v8"],
  sun: [
    "M8 5.2a2.8 2.8 0 1 0 0 5.6 2.8 2.8 0 0 0 0-5.6z",
    "M8 1.5v1.6M8 12.9v1.6M1.5 8h1.6M12.9 8h1.6M3.4 3.4l1.1 1.1M11.5 11.5l1.1 1.1M3.4 12.6l1.1-1.1M11.5 4.5l1.1-1.1",
  ],
  moon: ["M12.8 10.2A5.5 5.5 0 0 1 5.8 3.2a5.5 5.5 0 1 0 7 7z"],
};

export function icon(name, label) {
  const props = {
    viewBox: "0 0 16 16",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.5",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    focusable: "false",
  };
  if (label) {
    props.role = "img";
    props["aria-label"] = label;
  } else {
    props["aria-hidden"] = "true";
  }
  return s("svg", props, ...(PATHS[name] || PATHS.dash).map((d) => s("path", { d, pathLength: "1" })));
}

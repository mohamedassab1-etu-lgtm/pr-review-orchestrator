// The wave: one canvas drawing shared by every page, and the signature of this interface.
// Design note: it is not decoration. On Review it IS the pipeline: the lines enter at Ingest, split into
// three bundles for the three analysts and meet again at Join. Light moves along them as stages finish,
// and every finding of medium severity or above turns one line red. On Evaluation and Benchmark there is
// exactly one line per example, so a red line always stands for something that can be named.

import { reducedMotion } from "./motion.js";

/** Where each stage sits along the wave, as a share of the width. */
export const STAGE_X = { ingest: 0.05, plan: 0.17, dependency: 0.4, debt: 0.4, security: 0.4, join: 0.6, enrich: 0.71, verify: 0.82, synthesize: 0.92 };
/** Height of the trunk and distance between the three bundles, as a share of the canvas height. */
export const TRUNK_Y = 0.31;
export const HEAD_ROOM = 40; // pixels kept free for the page header, also on short screens
export const BUNDLE_GAP = 0.145;

const FRAME_MS = 32; // about 30 frames per second: calm enough, and light on a laptop that is also running a review
const TAU = Math.PI * 2;

const clamp = (v, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
function smooth(a, b, v) {
  const p = clamp((v - a) / (b - a));
  return p * p * (3 - 2 * p);
}

/**
 * @param {object} opts
 * @param {number} opts.count number of lines
 * @param {"free"|"pipe"} [opts.shape] free: one long swell; pipe: the shape of the pipeline
 * @param {boolean} [opts.data] true when every line stands for one item (drawn stronger)
 */
export function createWave({ count = 120, shape = "free", data = false }) {
  const canvas = document.createElement("canvas");
  canvas.className = "wave";
  canvas.setAttribute("aria-hidden", "true");
  const ctx = canvas.getContext("2d");
  const lines = Array.from({ length: count }, (_, i) => {
    const t = (i + 0.5) / count;
    const group = Math.min(2, Math.floor(t * 3));
    return { t, group, tg: t * 3 - group };
  });
  const now = { pipe: shape === "pipe" ? 1 : 0, lit: [1, 1, 1], rough: 0, grow: 0, red: 0, bend: 0 };
  const goal = { ...now, lit: [1, 1, 1], grow: 1 };
  let red = new Map(); // line index -> share of the width where the red starts
  let strong = new Set();
  let picked = -1;
  const pointer = { x: 0, y: 0 };
  let ink = [255, 255, 255];
  let alarm = [255, 67, 39];
  let W = 0;
  let H = 0;
  let clock = 0;
  let last = 0;
  let frame = 0;
  let onScreen = true;
  let mounted = false;

  /** Height of line i at u (0..1 along the width), in CSS pixels. */
  function lineY(line, u) {
    const { t, group, tg } = line;
    const e = Math.exp(-(((u - 0.66) * 2.5) ** 2));
    const free = (data ? 0.4 : 0.37) + (t - 0.5) * (0.08 + (data ? 0.5 : 0.62) * e) + Math.sin(u * 7 + t * 5 + clock * 0.35) * 0.05 * e + Math.sin(u * 15 - t * 9 + clock * 0.25) * 0.0145;
    let y = free;
    if (now.pipe > 0.001) {
      const open = smooth(STAGE_X.plan + 0.01, STAGE_X.debt - 0.08, u) * (1 - smooth(STAGE_X.debt + 0.07, STAGE_X.join - 0.01, u));
      const swell = 0.03 + 0.02 * open + 0.02 * Math.sin(u * 19) ** 2 * (1 - open);
      const bundle = TRUNK_Y + (group - 1) * BUNDLE_GAP * open + (tg - 0.5) * swell * open + (t - 0.5) * swell * (1 - open);
      const ripple = Math.sin(u * 11 + t * 6 + clock * 0.8) * 0.006;
      // A high impact score leaves the lines tangled and falling after Join; a clean PR leaves them parallel.
      const tangle = now.rough * smooth(STAGE_X.join, 1, u) * (Math.sin(u * 26 + t * 40 + clock * 0.5) * 0.035 + t * 0.26);
      const shape = (bundle + ripple + tangle) * (1 - HEAD_ROOM / H) + HEAD_ROOM / H;
      y = free + (shape - free) * now.pipe;
    }
    y *= H;
    if (now.bend > 0.01) {
      const d = (u * W - pointer.x) / 130;
      const v = (y - pointer.y) / 90;
      y += Math.sign(v || 1) * 26 * now.bend * Math.exp(-d * d - v * v);
    }
    return y;
  }

  function trace(line) {
    const step = W > 900 ? 10 : 7;
    ctx.beginPath();
    for (let x = -step; x <= W + step; x += step) ctx.lineTo(x, lineY(line, x / W));
  }

  const rgba = (c, a) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;

  function draw() {
    if (!W || !H) return;
    ctx.clearRect(0, 0, W, H);
    ctx.save();
    ctx.beginPath();
    ctx.rect(0, 0, W * now.grow, H);
    ctx.clip();
    const strokes = now.lit.map((lit) => {
      if (lit > 0.995) return rgba(ink, 1);
      const g = ctx.createLinearGradient(0, 0, W, 0);
      g.addColorStop(0, rgba(ink, 1));
      g.addColorStop(clamp(lit - 0.03), rgba(ink, 1));
      g.addColorStop(clamp(lit + 0.03), rgba(ink, 0.24));
      g.addColorStop(1, rgba(ink, 0.24));
      return g;
    });
    lines.forEach((line, i) => {
      if (red.has(i) || i === picked) return;
      ctx.globalAlpha = data ? (strong.size && !strong.has(i) ? 0.28 : 0.62) : 0.12 + 0.4 * Math.sin(line.t * Math.PI) ** 2;
      ctx.strokeStyle = strokes[line.group];
      ctx.lineWidth = data ? 1.2 : 0.9;
      trace(line);
      ctx.stroke();
    });
    for (const [i, from] of red) {
      if (i === picked) continue;
      ctx.globalAlpha = now.red;
      const g = ctx.createLinearGradient(0, 0, W, 0);
      g.addColorStop(0, rgba(from > 0 ? ink : alarm, from > 0 ? 0.4 : 1));
      g.addColorStop(clamp(from), rgba(from > 0 ? ink : alarm, from > 0 ? 0.4 : 1));
      g.addColorStop(clamp(from + 0.05), rgba(alarm, 1));
      g.addColorStop(1, rgba(alarm, 1));
      ctx.strokeStyle = g;
      ctx.lineWidth = 2.4;
      trace(lines[i]);
      ctx.stroke();
    }
    if (picked >= 0) {
      ctx.globalAlpha = 1;
      ctx.strokeStyle = rgba(red.has(picked) ? alarm : ink, 1);
      ctx.lineWidth = 3.4;
      trace(lines[picked]);
      ctx.stroke();
    }
    ctx.restore();
  }

  function settle(dt) {
    const k = 1 - Math.exp(-dt * 3.2);
    for (const key of ["pipe", "rough", "red", "bend"]) now[key] += (goal[key] - now[key]) * k;
    now.lit = now.lit.map((v, i) => v + (goal.lit[i] - v) * k);
    now.grow = Math.min(1, now.grow + dt / 1.5);
  }

  function readColours() {
    // The colours come from the stylesheet (color and caret-color of .wave), so the theme stays in one place.
    const css = getComputedStyle(canvas);
    const parse = (text, old) => (text.match(/[\d.]+/g) || old).slice(0, 3).map(Number);
    ink = parse(css.color, ink);
    alarm = parse(css.caretColor, alarm);
  }

  function resize() {
    const box = canvas.getBoundingClientRect();
    if (!box.width || !box.height) return;
    const ratio = Math.min(1.5, window.devicePixelRatio || 1);
    W = canvas.clientWidth;
    H = canvas.clientHeight;
    canvas.width = Math.round(W * ratio);
    canvas.height = Math.round(H * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    readColours();
    draw();
  }

  /** Draw the final state at once: used when motion is reduced. */
  function still() {
    Object.assign(now, goal, { lit: [...goal.lit], bend: 0 });
    draw();
  }

  function tick(time) {
    frame = 0;
    if (canvas.isConnected) mounted = true;
    else if (mounted) {
      destroy();
      return;
    }
    if (time - last >= FRAME_MS) {
      const dt = Math.min(0.1, (time - last) / 1000);
      last = time;
      clock = (clock + dt) % (TAU * 1000);
      settle(dt);
      draw();
    }
    wake();
  }
  function wake() {
    if (reducedMotion()) {
      still();
      return;
    }
    if (!frame && onScreen && !document.hidden) frame = requestAnimationFrame(tick);
  }

  const sizeWatch = new ResizeObserver(resize);
  const screenWatch = new IntersectionObserver(([e]) => {
    onScreen = e.isIntersecting;
    if (onScreen) wake();
  });
  const themeWatch = new MutationObserver(() => {
    readColours();
    draw();
  });
  sizeWatch.observe(canvas);
  screenWatch.observe(canvas);
  themeWatch.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  document.addEventListener("visibilitychange", wake);

  function destroy() {
    cancelAnimationFrame(frame);
    sizeWatch.disconnect();
    screenWatch.disconnect();
    themeWatch.disconnect();
    document.removeEventListener("visibilitychange", wake);
  }

  /** Let the lines part around the mouse. host: the element that receives the pointer events. */
  function follow(host) {
    host.addEventListener("pointermove", (e) => {
      if (e.pointerType !== "mouse") return;
      const box = canvas.getBoundingClientRect();
      pointer.x = e.clientX - box.left;
      pointer.y = e.clientY - box.top;
      goal.bend = 1;
    });
    host.addEventListener("pointerleave", () => {
      goal.bend = 0;
    });
  }

  wake();
  return {
    el: canvas,
    follow,
    destroy,
    /** Change the goals; the drawing eases towards them. */
    set(next) {
      if (next.shape) goal.pipe = next.shape === "pipe" ? 1 : 0;
      if (next.lit) goal.lit = [...next.lit];
      if (typeof next.rough === "number") goal.rough = next.rough;
      if (next.red) {
        red = next.red instanceof Map ? next.red : new Map([...next.red].map((i) => [i, 0]));
        now.red = 0;
        goal.red = 1;
      }
      if (next.strong) strong = new Set(next.strong);
      if ("picked" in next) picked = next.picked ?? -1;
      if (next.dark) now.lit = [0, 0, 0];
      wake();
    },
    /** Index of the line of one bundle (0 to 2) for its k-th finding: spread out, so two never touch. */
    lineOf(group, k) {
      const per = Math.floor(count / 3);
      return group * per + ((Math.floor(per / 2) + k * 9) % per);
    },
    /** Index of the line nearest to a mouse event, or -1 when none is close. */
    nearest(e, reach = 22) {
      const box = canvas.getBoundingClientRect();
      const u = (e.clientX - box.left) / box.width;
      const y = e.clientY - box.top;
      let best = -1;
      let gap = reach;
      lines.forEach((line, i) => {
        const d = Math.abs(lineY(line, u) - y);
        if (d < gap) {
          gap = d;
          best = i;
        }
      });
      return best;
    },
  };
}

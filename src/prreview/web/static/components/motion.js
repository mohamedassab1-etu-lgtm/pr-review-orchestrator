// Motion helpers. Design note: every animation explains something (work moving through the pipeline,
// a number being reached, an import being added). CSS does the drawing; this file only decides WHEN.
// With "reduce motion" switched on in the system, every helper jumps straight to the final state.

const reduceQuery = window.matchMedia("(prefers-reduced-motion: reduce)");
const waiting = new Map();

export function reducedMotion() {
  return reduceQuery.matches;
}

/** Scroll behaviour that respects the system setting. */
export function scrollMode() {
  return reducedMotion() ? "auto" : "smooth";
}

const observer = new IntersectionObserver(
  (entries) => {
    for (const e of entries) if (e.isIntersecting) release(e.target);
  },
  { rootMargin: "0px 0px -8% 0px" },
);

function release(el) {
  const fn = waiting.get(el);
  if (!fn) return;
  waiting.delete(el);
  observer.unobserve(el);
  fn();
}

/** Call fn once, the first time el is on screen (or at once when motion is reduced). */
export function whenVisible(el, fn) {
  if (reducedMotion()) {
    fn();
    return el;
  }
  // Elements of a page the user already left are never shown: drop them.
  for (const old of [...waiting.keys()]) {
    if (!old.dataset.seen || old.isConnected) continue;
    waiting.delete(old);
    observer.unobserve(old);
  }
  waiting.set(el, fn);
  observer.observe(el);
  requestAnimationFrame(() => {
    el.dataset.seen = "1";
  });
  return el;
}

/** Hold el in its "before" state (class wait) until it is on screen; CSS animates the change. */
export function reveal(el) {
  if (reducedMotion()) return el;
  el.classList.add("wait");
  return whenVisible(el, () => el.classList.remove("wait"));
}

// A printed report must be complete, also for the parts that were never scrolled to.
window.addEventListener("beforeprint", () => {
  for (const el of [...waiting.keys()]) release(el);
});

/** Count from 0 to a number. The final text is set exactly as given, so no rounding can change it. */
export function countUp(el, value, format, ms = 900) {
  const target = Number(value);
  el.textContent = format(target);
  if (reducedMotion() || !Number.isFinite(target) || target === 0) return el;
  el.textContent = format(0);
  whenVisible(el, () => {
    const t0 = performance.now();
    const step = (now) => {
      const p = Math.min(1, Math.max(0, (now - t0) / ms));
      el.textContent = format(p === 1 ? target : target * (1 - (1 - p) ** 4));
      if (p < 1 && !printing) requestAnimationFrame(step);
      else el.textContent = format(target);
    };
    requestAnimationFrame(step);
    // A background tab gets no animation frames: never leave a half-counted number on the page.
    setTimeout(() => {
      el.textContent = format(target);
    }, ms + 200);
  });
  return el;
}
let printing = false;
window.addEventListener("beforeprint", () => {
  printing = true;
});
window.addEventListener("afterprint", () => {
  printing = false;
});

/** Give each element its place in a stagger; CSS reads --i as a delay. Capped so long lists stay quick. */
export function stagger(elements, cap = 6) {
  [...elements].forEach((el, i) => el.style.setProperty("--i", String(Math.min(i, cap))));
  return elements;
}

/** Change the page inside a short cross-fade where the browser supports it. */
export function crossFade(change) {
  if (reducedMotion() || !document.startViewTransition || document.visibilityState !== "visible") {
    change();
    return;
  }
  // Resizing the window during the fade aborts it; the page itself has already changed, so ignore that.
  const fade = document.startViewTransition(change);
  for (const step of [fade.ready, fade.finished]) step.catch(() => {});
}

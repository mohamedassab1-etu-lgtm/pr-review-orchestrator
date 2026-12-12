// API client. Every /api call carries the X-Prreview-Token header (the 7a backend accepts no other way).

const TOKEN_KEY = "prreview.token";

let token = null;
let authFailedHandler = () => {};

export class ApiError extends Error {
  constructor(status, detail) {
    super(detail || `HTTP ${status}`);
    this.status = status;
  }
}

/**
 * Read the token once from ?token=..., keep it in sessionStorage (cleared when the tab closes),
 * and remove it from the address bar so it does not stay in history or screenshots.
 */
export function initToken() {
  const url = new URL(window.location.href);
  const fromUrl = url.searchParams.get("token");
  if (fromUrl) {
    sessionStorage.setItem(TOKEN_KEY, fromUrl);
    url.searchParams.delete("token");
    const rest = url.searchParams.toString();
    window.history.replaceState(null, "", `${url.pathname}${rest ? `?${rest}` : ""}${url.hash}`);
  }
  token = sessionStorage.getItem(TOKEN_KEY);
  return Boolean(token);
}

export function onAuthFailed(handler) {
  authFailedHandler = handler;
}

function headers(extra = {}) {
  return { "X-Prreview-Token": token || "", ...extra };
}

async function handle(response) {
  if (response.status === 401) {
    authFailedHandler();
    throw new ApiError(401, "Missing or invalid token");
  }
  if (!response.ok) {
    let detail = "";
    try {
      const body = await response.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      detail = response.statusText;
    }
    throw new ApiError(response.status, detail);
  }
  return response;
}

export async function apiGet(path, { signal } = {}) {
  const r = await handle(await fetch(`/api${path}`, { headers: headers(), cache: "no-store", signal }));
  return r.json();
}

export async function apiText(path, { signal } = {}) {
  const r = await handle(await fetch(`/api${path}`, { headers: headers(), cache: "no-store", signal }));
  return r.text();
}

export async function apiPost(path, body, { signal } = {}) {
  const r = await handle(
    await fetch(`/api${path}`, {
      method: "POST",
      headers: headers({ "Content-Type": "application/json" }),
      body: JSON.stringify(body ?? {}),
      signal,
    }),
  );
  return r.json();
}

// Read-only payloads that do not change while the server runs (evaluation results, manifest).
const memo = new Map();
export function apiGetCached(path) {
  if (!memo.has(path)) {
    const p = apiGet(path).catch((err) => {
      memo.delete(path);
      throw err;
    });
    memo.set(path, p);
  }
  return memo.get(path);
}

/**
 * Follow the Server-Sent Events stream of a run.
 * Design note: the browser's EventSource cannot send custom headers, and the backend accepts the
 * token only as a header, so we read the stream with fetch() and parse "event:" / "data:" lines.
 */
export async function streamRunEvents(runId, onEvent, signal) {
  const response = await handle(
    await fetch(`/api/runs/${encodeURIComponent(runId)}/events`, {
      headers: headers({ Accept: "text/event-stream" }),
      cache: "no-store",
      signal,
    }),
  );
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut = buffer.search(/\r?\n\r?\n/);
    while (cut !== -1) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut).replace(/^\r?\n\r?\n/, "");
      dispatchBlock(block, onEvent);
      cut = buffer.search(/\r?\n\r?\n/);
    }
  }
}

function dispatchBlock(block, onEvent) {
  let name = "message";
  const data = [];
  for (const line of block.split(/\r?\n/)) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return;
  try {
    onEvent(name, JSON.parse(data.join("\n")));
  } catch {
    // A malformed line is ignored; the final state is always re-read from GET /api/runs/{id}.
  }
}

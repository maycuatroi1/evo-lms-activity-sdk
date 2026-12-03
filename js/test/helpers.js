// Fakes for the tests: a frame window with its parent, a ticket, and the school's service.

export const PAGE = "https://hcmue.evobright.edu.vn";
export const SERVICE = "https://activity.school.example/api";

export function base64url(bytes) {
  return Buffer.from(bytes).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

export function makeTicket(claims = {}) {
  const body = {
    v: "1",
    sid: "11111111-1111-4111-8111-111111111111",
    act: "22222222-2222-4222-8222-222222222222",
    lrn: "33333333-3333-4333-8333-333333333333",
    role: "learner",
    ro: false,
    nonce: "ab".repeat(16),
    iat: 1700000000,
    exp: 1700000600,
    ...claims,
  };
  return `elt1.${base64url(JSON.stringify(body))}.${base64url(crypto.getRandomValues(new Uint8Array(32)))}`;
}

export function memoryStorage() {
  const map = new Map();
  return {
    map,
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
  };
}

export function makeFrame({ ancestorOrigins } = {}) {
  const listeners = new Map();
  const sent = [];
  const frame = { sent, height: 320, observer: null };
  const parent = {
    postMessage(data, targetOrigin) {
      sent.push({ data: structuredClone(data), targetOrigin });
    },
  };
  const html = { dataset: {}, style: {}, getBoundingClientRect: () => ({ height: frame.height }) };
  frame.html = html;
  frame.win = {
    parent,
    location: ancestorOrigins ? { ancestorOrigins } : {},
    document: { documentElement: html },
    crypto: globalThis.crypto,
    ResizeObserver: class {
      constructor(callback) {
        frame.observer = { callback, disconnected: false };
      }
      observe() {}
      disconnect() {
        frame.observer.disconnected = true;
      }
    },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, new Set());
      listeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      listeners.get(type)?.delete(fn);
    },
  };
  frame.listenerCount = (type) => listeners.get(type)?.size ?? 0;
  frame.dispatch = (data, { origin = PAGE, source = parent } = {}) => {
    for (const fn of listeners.get("message") ?? []) fn({ data, origin, source });
  };
  frame.init = (payload = {}, opts) =>
    frame.dispatch(
      {
        v: 1,
        type: "evo:init",
        payload: { launch_token: makeTicket(), locale: "vi", read_only: false, theme: "light", ...payload },
      },
      opts,
    );
  frame.of = (type) => sent.filter((m) => m.data.type === type);
  return frame;
}

export const CONTEXT = {
  launch_session_id: "11111111-1111-4111-8111-111111111111",
  read_only: false,
  activity: {
    id: "22222222-2222-4222-8222-222222222222",
    type_key: "flashcards",
    package_version: "1.0.0",
    title: "Thẻ ghi nhớ",
    config: { cards: 3 },
    is_graded: true,
    max_score: "10.00",
  },
  learner: { id: "33333333-3333-4333-8333-333333333333", display_name: "Học viên" },
  course_class: { id: "44444444-4444-4444-8444-444444444444", code: "LOP-1" },
  attempt: { index: 1, remaining: null, deadline_at: null },
};

/** A fake fetch for the school's service; `routes` maps "METHOD /path" to a handler or a status. */
export function makeService(routes = {}) {
  const calls = [];
  const state = { down: false };
  const defaults = {
    "POST /launch": () => ({ status: 200, body: { session_token: "svc-session-1", context: CONTEXT, state: { seen: 0 }, progress: 0 } }),
    "PUT /state": () => ({ status: 200, body: { ok: true } }),
    "POST /submit": (body) => ({ status: 200, body: { progress: 100, completed: true, state: {}, echo: body.submission_id } }),
  };
  async function fetch(url, init) {
    const path = url.slice(SERVICE.length);
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ url, path, method: init.method, init, body });
    if (state.down) throw new TypeError("Failed to fetch");
    const handler = routes[`${init.method} ${path}`] ?? defaults[`${init.method} ${path}`];
    if (!handler) return response(404, { code: "invalid_request", detail: "no route" });
    const out = handler(body);
    return response(out.status, out.body);
  }
  return { fetch, calls, state };
}

function response(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => {
      if (body === undefined) throw new SyntaxError("no body");
      return body;
    },
  };
}

export const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

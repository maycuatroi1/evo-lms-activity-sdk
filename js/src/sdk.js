// The SDK a frontend bundle uses inside the LMS frame: handshake with the class page, launch
// through the school's service, saves and submissions with a local draft, height and theme.

import { ActivitySdkError, isContractCode } from "./errors.js";
import { createDraftStore, draftKey, ownLocalStorage } from "./drafts.js";
import {
  MAX_ERROR_DETAIL,
  MAX_HEIGHT,
  MESSAGE,
  envelope,
  normalizeOrigin,
  parseEnvelope,
  parseInit,
  parseTheme,
} from "./protocol.js";
import { createServiceClient } from "./service.js";
import { decodeLaunchClaims } from "./ticket.js";

export const DEFAULTS = Object.freeze({
  // UC CCACT-434 BR005: the page stops waiting after 20 seconds.
  initTimeoutMs: 20000,
  requestTimeoutMs: 15000,
  retryDelaysMs: Object.freeze([2000, 4000, 8000, 16000, 30000]),
});

/**
 * @param {import("./index.js").ActivitySdkOptions} options
 */
export function createActivitySdk(options = {}) {
  const win = options.window ?? globalThis.window;
  if (!win) throw new ActivitySdkError("invalid_option", "no window: run in a browser or pass options.window");
  if (!Array.isArray(options.parentOrigins) || options.parentOrigins.length === 0) {
    throw new ActivitySdkError("invalid_option", "parentOrigins must list the origins of the class page");
  }
  let parentOrigins;
  let service;
  try {
    parentOrigins = options.parentOrigins.map(normalizeOrigin);
    service = createServiceClient({
      baseUrl: options.serviceBaseUrl,
      fetch: options.fetch ?? globalThis.fetch?.bind(globalThis),
      timeoutMs: options.requestTimeoutMs ?? DEFAULTS.requestTimeoutMs,
    });
  } catch (error) {
    throw new ActivitySdkError("invalid_option", error.message);
  }
  const initTimeoutMs = options.initTimeoutMs ?? DEFAULTS.initTimeoutMs;
  const retryDelaysMs = options.retryDelaysMs ?? DEFAULTS.retryDelaysMs;
  const storage = options.storage !== undefined ? options.storage : ownLocalStorage(win);
  const applyTheme = options.applyTheme ?? true;
  const autoResize = options.autoResize ?? true;
  const doc = win.document ?? null;

  const handlers = { theme: new Set(), readonly: new Set(), pending: new Set() };
  const outcomes = new WeakMap();
  let started = null;
  let destroyed = false;
  let pinnedOrigin = null;
  let init = null;
  let resolveInit = null;
  let rejectInit = null;
  let sessionToken = null;
  let readOnly = false;
  let theme = "light";
  let drafts = createDraftStore(null, null);
  let pending = { state: null, submissions: [] };
  let queue = Promise.resolve();
  let retryTimer = null;
  let retryIndex = 0;
  let outage = false;
  let pendingSignalled = false;
  let lastHeight = -1;
  let resizeObserver = null;

  function destroyedError() {
    return new ActivitySdkError("destroyed", "the SDK instance was destroyed");
  }

  function emit(name, value) {
    for (const fn of handlers[name]) {
      try {
        fn(value);
      } catch (error) {
        setTimeout(() => {
          throw error;
        }, 0);
      }
    }
  }

  // Every message leaves with the pinned origin of the page as targetOrigin, never "*".
  function post(type, payload) {
    if (!pinnedOrigin || destroyed) return;
    win.parent.postMessage(envelope(type, payload), pinnedOrigin);
  }

  function sayHello() {
    const ancestors = win.location?.ancestorOrigins;
    const targets = ancestors && ancestors.length > 0
      ? parentOrigins.filter((origin) => origin === ancestors[0])
      : parentOrigins;
    for (const origin of targets) win.parent.postMessage(envelope(MESSAGE.HELLO, {}), origin);
  }

  function setTheme(value) {
    theme = value;
    if (applyTheme && doc?.documentElement) {
      doc.documentElement.dataset.evoTheme = value;
      doc.documentElement.style.colorScheme = value;
    }
  }

  function setReadOnly() {
    if (readOnly) return;
    readOnly = true;
    clearRetry();
    emit("readonly", true);
  }

  function onMessage(event) {
    if (destroyed || event.source !== win.parent) return;
    const message = parseEnvelope(event.data);
    if (!message) return;
    if (pinnedOrigin ? event.origin !== pinnedOrigin : !parentOrigins.includes(event.origin)) return;
    switch (message.type) {
      case MESSAGE.INIT: {
        if (init) return; // the first valid evo:init wins; the ticket is single use anyway
        try {
          init = parseInit(message.payload);
        } catch (error) {
          win.parent.postMessage(
            envelope(MESSAGE.ERROR, { code: "invalid_request", detail: error.message }),
            event.origin,
          );
          return;
        }
        pinnedOrigin = event.origin;
        readOnly = init.readOnly;
        setTheme(init.theme);
        resolveInit?.(init);
        return;
      }
      case MESSAGE.THEME: {
        if (!init) return;
        let value;
        try {
          value = parseTheme(message.payload);
        } catch {
          return;
        }
        if (value === theme) return;
        setTheme(value);
        emit("theme", value);
        return;
      }
      case MESSAGE.READ_ONLY:
        if (init && message.payload.read_only === true) setReadOnly();
        return;
      default:
    }
  }

  function onOnline() {
    if (hasPending()) flushQueued().catch(() => {});
  }

  function hasPending() {
    return Boolean(pending.state) || pending.submissions.length > 0;
  }

  function signalPending() {
    const now = hasPending();
    if (now === pendingSignalled) return;
    pendingSignalled = now;
    post(MESSAGE.DRAFT, { pending: now });
    emit("pending", now);
  }

  function clearRetry() {
    if (retryTimer) clearTimeout(retryTimer);
    retryTimer = null;
  }

  function scheduleRetry() {
    if (retryTimer || destroyed) return;
    const delay = retryDelaysMs[Math.min(retryIndex, retryDelaysMs.length - 1)];
    retryIndex += 1;
    retryTimer = setTimeout(() => {
      retryTimer = null;
      flushQueued().catch(() => {});
    }, delay);
  }

  function dropBody(body) {
    if (pending.state === body) pending.state = null;
    else pending.submissions = pending.submissions.filter((item) => item !== body);
  }

  function reflectSubmitResult(result) {
    if (Number.isInteger(result.progress) && result.progress >= 0 && result.progress <= 100) {
      post(MESSAGE.PROGRESS, { progress: result.progress });
    }
    if (result.completed === true) post(MESSAGE.COMPLETE, {});
  }

  // Sends the draft in order: the latest state, then each submission. A retryable failure keeps
  // the rest for later; any other failure drops the body it concerns and goes on.
  async function doFlush() {
    clearRetry();
    while (!destroyed && !readOnly && sessionToken && hasPending()) {
      const isState = Boolean(pending.state);
      const body = isState ? pending.state : pending.submissions[0];
      try {
        const result = isState
          ? await service.saveState(sessionToken, body)
          : await service.submit(sessionToken, body);
        outcomes.set(body, { result });
        dropBody(body);
        drafts.save(pending);
        retryIndex = 0;
        outage = false;
        if (!isState) reflectSubmitResult(result);
      } catch (error) {
        if (error.code === "invalid_credential") {
          // The service no longer knows this session (restarted, token expired): keep the draft,
          // stop sending, and let the page offer to reopen (UC CCACT-434 A4). The next launch
          // restores the draft into session.state and resends it.
          sessionToken = null;
          clearRetry();
          post(MESSAGE.ERROR, { code: error.code });
          break;
        }
        if (error.retryable) {
          if (!outage) post(MESSAGE.ERROR, { code: "upstream_unavailable" });
          outage = true;
          scheduleRetry();
          break;
        }
        outcomes.set(body, { error });
        dropBody(body);
        if (error.code === "service_suspended" || error.code === "package_version_revoked") {
          // UC CCACT-434 B3: writes after revocation are refused for good; go read only.
          for (const other of [pending.state, ...pending.submissions]) if (other) outcomes.set(other, { error });
          pending = { state: null, submissions: [] };
          setReadOnly();
        }
        drafts.save(pending);
        post(MESSAGE.ERROR, { code: error.code });
      }
    }
    signalPending();
  }

  function flushQueued() {
    const run = queue.then(doFlush);
    queue = run.catch(() => {});
    return run;
  }

  async function write(kind, body) {
    if (destroyed) throw destroyedError();
    if (readOnly) throw new ActivitySdkError("read_only", "this launch is read only");
    if (kind === "state") {
      if (pending.state) outcomes.set(pending.state, { superseded: true });
      pending.state = body;
    } else {
      pending.submissions.push(body);
    }
    drafts.save(pending);
    await flushQueued();
    const outcome = outcomes.get(body);
    if (!outcome) return { status: "pending" };
    if (outcome.superseded) return { status: "superseded" };
    if (outcome.error) throw outcome.error;
    return { status: "saved", result: outcome.result };
  }

  function measure() {
    const el = doc?.documentElement;
    return el ? el.getBoundingClientRect().height : 0;
  }

  function resize(height) {
    const value = height === undefined ? measure() : height;
    if (typeof value !== "number" || !Number.isFinite(value) || value < 0) {
      throw new TypeError("height must be a number of pixels >= 0");
    }
    const px = Math.min(Math.ceil(value), MAX_HEIGHT);
    if (px === lastHeight) return;
    lastHeight = px;
    post(MESSAGE.RESIZE, { height: px });
  }

  function startAutoResize() {
    if (!autoResize || !doc?.documentElement) return;
    const Observer = win.ResizeObserver;
    if (typeof Observer === "function") {
      resizeObserver = new Observer(() => resize());
      resizeObserver.observe(doc.documentElement);
    }
    resize();
  }

  function makeSession(launched, restored) {
    const session = {
      context: launched.context,
      state: restored ? restored.state : launched.state ?? {},
      progress: restored && Number.isInteger(restored.progress)
        ? restored.progress
        : Number.isInteger(launched.progress) ? launched.progress : 0,
      restoredDraft: Boolean(restored),
      locale: init.locale,
      get theme() {
        return theme;
      },
      get readOnly() {
        return readOnly;
      },
      get pending() {
        return hasPending();
      },
      saveState(state, { progress } = {}) {
        if (state === null || typeof state !== "object" || Array.isArray(state)) {
          return Promise.reject(new TypeError("state must be a JSON object"));
        }
        const body = { state };
        if (progress !== undefined) {
          if (!Number.isInteger(progress) || progress < 0 || progress > 100) {
            return Promise.reject(new TypeError("progress must be an integer from 0 to 100"));
          }
          body.progress = progress;
        }
        return write("state", body);
      },
      async submit(payload, { submissionId } = {}) {
        if (payload === null || typeof payload !== "object" || Array.isArray(payload)) {
          throw new TypeError("payload must be a JSON object");
        }
        const body = {
          submission_id: submissionId ?? (win.crypto ?? globalThis.crypto).randomUUID(),
          payload,
          submitted_at: new Date().toISOString(),
        };
        const outcome = await write("submit", body);
        return { ...outcome, submission_id: body.submission_id };
      },
      flush() {
        if (destroyed) return Promise.reject(destroyedError());
        return flushQueued().then(() => !hasPending());
      },
      reportProgress(progress) {
        if (!Number.isInteger(progress) || progress < 0 || progress > 100) {
          throw new TypeError("progress must be an integer from 0 to 100");
        }
        post(MESSAGE.PROGRESS, { progress });
      },
      complete() {
        post(MESSAGE.COMPLETE, {});
      },
      reportError(code, detail) {
        if (!isContractCode(code)) throw new TypeError(`not a contract error code: ${code}`);
        const payload = { code };
        if (detail !== undefined) payload.detail = String(detail).slice(0, MAX_ERROR_DETAIL);
        post(MESSAGE.ERROR, payload);
      },
      resize,
      on(name, fn) {
        if (!handlers[name]) throw new TypeError(`unknown event: ${name}`);
        handlers[name].add(fn);
        return () => handlers[name].delete(fn);
      },
      destroy,
    };
    return session;
  }

  async function run() {
    if (destroyed) throw destroyedError();
    if (!win.parent || win.parent === win) {
      throw new ActivitySdkError("not_embedded", "the bundle is not inside the LMS frame");
    }
    const initPromise = new Promise((resolve, reject) => {
      resolveInit = resolve;
      rejectInit = reject;
    });
    win.addEventListener("message", onMessage);
    win.addEventListener("online", onOnline);
    const timer = setTimeout(() => {
      win.removeEventListener("message", onMessage);
      win.removeEventListener("online", onOnline);
      rejectInit(new ActivitySdkError("init_timeout", "no evo:init from an allowed parent origin"));
    }, initTimeoutMs);
    sayHello();
    let received;
    try {
      received = await initPromise;
    } finally {
      clearTimeout(timer);
    }
    const launchToken = received.launchToken;
    // The ticket goes to the school's service once, then the SDK forgets it.
    received.launchToken = null;
    const claims = decodeLaunchClaims(launchToken);
    drafts = createDraftStore(storage, draftKey(claims));
    pending = drafts.load();
    let launched;
    try {
      launched = await service.launch(launchToken);
    } catch (error) {
      post(MESSAGE.ERROR, { code: error.code });
      throw error;
    }
    if (destroyed) throw destroyedError();
    sessionToken = launched.session_token;
    if (launched.context.read_only === true) readOnly = true;
    // A state saved in an earlier launch that the service never took wins over on_launch's state,
    // so the app shows it and the next saveState does not overwrite it (BR006).
    const restored = pending.state && !readOnly ? pending.state : null;
    const session = makeSession(launched, restored);
    startAutoResize();
    post(MESSAGE.READY, {});
    if (hasPending() && !readOnly) {
      signalPending();
      flushQueued().catch(() => {});
    }
    return session;
  }

  function destroy() {
    if (destroyed) return;
    destroyed = true;
    win.removeEventListener("message", onMessage);
    win.removeEventListener("online", onOnline);
    resizeObserver?.disconnect();
    clearRetry();
    rejectInit?.(destroyedError());
  }

  return {
    /** Waits for evo:init, launches through the school's service, and resolves with the session. */
    start() {
      if (!started) started = run();
      return started;
    },
    destroy,
  };
}

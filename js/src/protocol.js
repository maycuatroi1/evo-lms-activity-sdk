// postMessage protocol between the class page (the frame host) and the activity bundle.
// Documented in js/PROTOCOL.md; the frame of evo-lms-angular follows it.

export const PROTOCOL_VERSION = 1;

export const MESSAGE = Object.freeze({
  // page -> package
  INIT: "evo:init",
  THEME: "evo:theme",
  READ_ONLY: "evo:read_only",
  // package -> page
  HELLO: "evo:hello",
  READY: "evo:ready",
  RESIZE: "evo:resize",
  PROGRESS: "evo:progress",
  COMPLETE: "evo:complete",
  ERROR: "evo:error",
  DRAFT: "evo:draft",
});

export const PAGE_TO_PACKAGE = Object.freeze([MESSAGE.INIT, MESSAGE.THEME, MESSAGE.READ_ONLY]);
export const PACKAGE_TO_PAGE = Object.freeze([
  MESSAGE.HELLO,
  MESSAGE.READY,
  MESSAGE.RESIZE,
  MESSAGE.PROGRESS,
  MESSAGE.COMPLETE,
  MESSAGE.ERROR,
  MESSAGE.DRAFT,
]);

export const THEMES = Object.freeze(["light", "dark"]);
export const MAX_HEIGHT = 100000;
export const MAX_ERROR_DETAIL = 500;

const LAUNCH_TOKEN_RE = /^elt1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const LOCALE_RE = /^[a-z]{2}(-[A-Z]{2})?$/;

export function envelope(type, payload = {}) {
  return { v: PROTOCOL_VERSION, type, payload };
}

/** The {type, payload} of an EVO message, or null for anything else on the channel. */
export function parseEnvelope(data) {
  if (data === null || typeof data !== "object" || Array.isArray(data)) return null;
  if (data.v !== PROTOCOL_VERSION) return null;
  if (typeof data.type !== "string" || !data.type.startsWith("evo:")) return null;
  const payload = data.payload ?? {};
  if (payload === null || typeof payload !== "object" || Array.isArray(payload)) return null;
  return { type: data.type, payload };
}

/** Checks the payload of evo:init; throws TypeError naming the bad field. Unknown fields are ignored. */
export function parseInit(payload) {
  const { launch_token: launchToken, locale, read_only: readOnly, theme } = payload;
  if (typeof launchToken !== "string" || !LAUNCH_TOKEN_RE.test(launchToken)) {
    throw new TypeError("evo:init launch_token is missing or not an elt1 ticket");
  }
  if (typeof locale !== "string" || !LOCALE_RE.test(locale)) {
    throw new TypeError("evo:init locale must look like vi or en");
  }
  if (typeof readOnly !== "boolean") throw new TypeError("evo:init read_only must be a boolean");
  if (!THEMES.includes(theme)) throw new TypeError("evo:init theme must be light or dark");
  return { launchToken, locale, readOnly, theme };
}

export function parseTheme(payload) {
  if (!THEMES.includes(payload.theme)) throw new TypeError("evo:theme theme must be light or dark");
  return payload.theme;
}

/** Checks an origin written by the package author: scheme://host[:port], https, or http on loopback. */
export function normalizeOrigin(origin) {
  let url;
  try {
    url = new URL(origin);
  } catch {
    throw new TypeError(`not an origin: ${String(origin)}`);
  }
  if (url.origin !== origin) throw new TypeError(`not an origin (write scheme://host[:port] only): ${origin}`);
  if (url.protocol !== "https:" && !(url.protocol === "http:" && isLoopback(url.hostname))) {
    throw new TypeError(`origin must use https: ${origin}`);
  }
  return url.origin;
}

export function isLoopback(hostname) {
  return hostname === "localhost" || hostname === "127.0.0.1" || hostname === "[::1]";
}

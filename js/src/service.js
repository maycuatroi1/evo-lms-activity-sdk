// HTTP client of the school's service. The bundle talks to this service only, never to the LMS;
// the routes are listed in js/PROTOCOL.md and served by `evo-activity serve` of the Python package.

import { ActivitySdkError, isContractCode } from "./errors.js";
import { isLoopback } from "./protocol.js";

export const SERVICE_ROUTES = Object.freeze({
  launch: { method: "POST", path: "/launch" },
  state: { method: "PUT", path: "/state" },
  submit: { method: "POST", path: "/submit" },
});

/** Checks serviceBaseUrl: https (http on loopback), no credentials, no query or fragment. */
export function normalizeServiceBaseUrl(baseUrl) {
  let url;
  try {
    url = new URL(baseUrl);
  } catch {
    throw new TypeError("serviceBaseUrl must be an absolute URL");
  }
  if (url.protocol !== "https:" && !(url.protocol === "http:" && isLoopback(url.hostname))) {
    throw new TypeError("serviceBaseUrl must use https");
  }
  if (url.username || url.password) throw new TypeError("serviceBaseUrl must not carry user:password@");
  if (url.search || url.hash) throw new TypeError("serviceBaseUrl must not carry a query or a fragment");
  return url.origin + url.pathname.replace(/\/+$/, "");
}

/**
 * @param {{baseUrl: string, fetch: typeof fetch, timeoutMs: number}} options
 */
export function createServiceClient({ baseUrl, fetch: fetchImpl, timeoutMs }) {
  const base = normalizeServiceBaseUrl(baseUrl);
  if (typeof fetchImpl !== "function") throw new TypeError("fetch is not available");

  async function call(route, body, sessionToken) {
    const headers = { "content-type": "application/json", accept: "application/json" };
    if (sessionToken) headers.authorization = `Bearer ${sessionToken}`;
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    let response;
    try {
      response = await fetchImpl(base + route.path, {
        method: route.method,
        headers,
        body: JSON.stringify(body),
        // The service authenticates the bundle by the session token it issued, not by cookies.
        credentials: "omit",
        referrerPolicy: "no-referrer",
        cache: "no-store",
        mode: "cors",
        signal: controller.signal,
      });
    } catch {
      throw new ActivitySdkError("upstream_unavailable", "the activity service did not answer", {
        status: 0,
        retryable: true,
      });
    } finally {
      clearTimeout(timer);
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) throw errorFromResponse(response.status, data);
    if (data === null || typeof data !== "object" || Array.isArray(data)) {
      throw new ActivitySdkError("internal_error", "the activity service answered without a JSON object", {
        status: response.status,
      });
    }
    return data;
  }

  return {
    baseUrl: base,
    async launch(launchToken) {
      const data = await call(SERVICE_ROUTES.launch, { launch_token: launchToken });
      if (typeof data.session_token !== "string" || data.session_token === "") {
        throw new ActivitySdkError("internal_error", "launch answer has no session_token", { status: 200 });
      }
      if (data.context === null || typeof data.context !== "object" || typeof data.context.launch_session_id !== "string") {
        throw new ActivitySdkError("internal_error", "launch answer has no context", { status: 200 });
      }
      return data;
    },
    saveState(sessionToken, body) {
      return call(SERVICE_ROUTES.state, body, sessionToken);
    },
    submit(sessionToken, body) {
      return call(SERVICE_ROUTES.submit, body, sessionToken);
    },
  };
}

function errorFromResponse(status, data) {
  const retryable = status >= 500 || status === 408 || status === 429;
  const code = data && typeof data.code === "string" && isContractCode(data.code)
    ? data.code
    : retryable
      ? "upstream_unavailable"
      : "internal_error";
  const detail = data && typeof data.detail === "string" ? data.detail : `HTTP ${status}`;
  return new ActivitySdkError(code, detail, { status, retryable: retryable || code === "upstream_unavailable" });
}

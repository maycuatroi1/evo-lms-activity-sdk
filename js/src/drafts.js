// Draft of the learner's writes that the service did not take yet (UC CCACT-434 BR006). It lives in
// the storage of the package's own origin; the SDK never reads or writes the page's storage.
// Bodies only: no ticket, no session token.

const PREFIX = "evo-activity-sdk:v1:draft:";

export function draftKey(claims) {
  if (!claims || typeof claims.act !== "string" || typeof claims.lrn !== "string") return null;
  return `${PREFIX}${claims.act}:${claims.lrn}`;
}

/** Storage of the bundle's own window, or null when the sandbox forbids it. */
export function ownLocalStorage(win) {
  try {
    const storage = win.localStorage;
    return storage && typeof storage.getItem === "function" ? storage : null;
  } catch {
    return null;
  }
}

/**
 * @param {Storage | null} storage
 * @param {string | null} key
 */
export function createDraftStore(storage, key) {
  const usable = Boolean(storage && key);
  return {
    load() {
      const empty = { state: null, submissions: [] };
      if (!usable) return empty;
      try {
        const raw = storage.getItem(key);
        if (!raw) return empty;
        const draft = JSON.parse(raw);
        return {
          state: draft && typeof draft.state === "object" ? draft.state : null,
          submissions: Array.isArray(draft?.submissions) ? draft.submissions : [],
        };
      } catch {
        return empty;
      }
    },
    save(draft) {
      if (!usable) return;
      try {
        if (!draft.state && draft.submissions.length === 0) storage.removeItem(key);
        else storage.setItem(key, JSON.stringify(draft));
      } catch {
        // Quota or sandbox: the draft stays in memory for this page only.
      }
    },
  };
}

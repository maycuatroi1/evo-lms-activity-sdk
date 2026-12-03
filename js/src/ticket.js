// Reading the claims of a launch ticket (elt1). They prove nothing: only the LMS, through the
// school's service, confirms a ticket. The SDK reads them to key the local draft.

/**
 * @param {string} launchToken
 * @returns {{v?: string, sid?: string, act?: string, lrn?: string, role?: string, ro?: boolean, exp?: number} | null}
 */
export function decodeLaunchClaims(launchToken) {
  const parts = String(launchToken).split(".");
  if (parts.length !== 3 || parts[0] !== "elt1") return null;
  try {
    const b64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const padded = b64 + "=".repeat((4 - (b64.length % 4)) % 4);
    const binary = atob(padded);
    const bytes = Uint8Array.from(binary, (ch) => ch.charCodeAt(0));
    const claims = JSON.parse(new TextDecoder().decode(bytes));
    return claims !== null && typeof claims === "object" && !Array.isArray(claims) ? claims : null;
  } catch {
    return null;
  }
}

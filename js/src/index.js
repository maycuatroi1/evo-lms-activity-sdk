// EVO LMS Activity SDK, frontend side: the library a bundle uses inside the LMS frame.
// The postMessage protocol and the routes of the school's service are in js/PROTOCOL.md.

// Version of contracts/activity-sdk.contract.json this package targets.
export const CONTRACT_VERSION = "1.0";

export { createActivitySdk, DEFAULTS } from "./sdk.js";
export { ActivitySdkError, ERROR_CODES, LOCAL_ERROR_CODES } from "./errors.js";
export { MESSAGE, PACKAGE_TO_PAGE, PAGE_TO_PACKAGE, PROTOCOL_VERSION, THEMES } from "./protocol.js";
export { SERVICE_ROUTES } from "./service.js";
export { decodeLaunchClaims } from "./ticket.js";

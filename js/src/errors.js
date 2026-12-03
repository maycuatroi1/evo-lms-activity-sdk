// Errors of the frontend SDK.

// Mirrors `error_codes` of contracts/activity-sdk.contract.json (contract v1): the code an answer
// carries and the HTTP status that goes with it. A test keeps the two equal.
export const ERROR_CODES = Object.freeze({
  invalid_request: 400,
  invalid_manifest: 422,
  type_key_invalid: 422,
  type_key_reserved: 422,
  invalid_credential: 401,
  service_suspended: 403,
  scope_forbidden: 403,
  launch_token_not_found: 404,
  launch_token_expired: 410,
  launch_token_consumed: 409,
  activity_not_in_tenant: 404,
  learner_not_in_session: 404,
  package_version_revoked: 409,
  activity_locked: 403,
  type_not_scored: 422,
  score_out_of_range: 422,
  idempotency_conflict: 409,
  upstream_unavailable: 502,
  internal_error: 500,
  // Package and credential admin of Company Console (step 41).
  self_approve_forbidden: 403,
  reason_required: 422,
  version_not_submitted: 409,
  credential_not_found: 404,
  credential_revoked: 409,
  tenant_not_bound: 409,
  invalid_scope: 422,
  // Activity packages of a school, managed by its System Admin from the LMS (step 42).
  permission_denied: 403,
  upload_not_found: 404,
  version_not_draft: 409,
  review_pending: 409,
  version_not_approved: 409,
  no_previous_version: 409,
  // Extension activities of a class, created by its instructors from the LMS (step 44).
  invalid_config: 422,
  package_not_available: 409,
  class_ended: 409,
});

// Codes the SDK raises in the browser without any answer from a server. They never travel in an
// `evo:error` message: the page only sees contract codes.
export const LOCAL_ERROR_CODES = Object.freeze([
  "not_embedded", // the bundle is not inside a frame
  "init_timeout", // no valid evo:init came in time
  "read_only", // a write was asked in a read-only launch
  "destroyed", // the SDK instance was destroyed
  "invalid_option", // createActivitySdk got a bad option
]);

export class ActivitySdkError extends Error {
  /**
   * @param {string} code a contract code or one of LOCAL_ERROR_CODES
   * @param {string} message
   * @param {{status?: number, retryable?: boolean}} [extra]
   */
  constructor(code, message, extra = {}) {
    super(message);
    this.name = "ActivitySdkError";
    this.code = code;
    this.status = extra.status ?? ERROR_CODES[code];
    this.retryable = extra.retryable ?? false;
  }
}

export function isContractCode(code) {
  return Object.prototype.hasOwnProperty.call(ERROR_CODES, code);
}

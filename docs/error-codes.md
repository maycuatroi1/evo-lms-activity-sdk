# Error codes

Every error, from the LMS to your service and from your service to the frontend bundle, has the
body `{code, detail, errors?}`. Branch on `code`, never on `detail` (free text, for logs). The
codes and their HTTP statuses are `error_codes` of contract v1
([`contracts/activity-sdk.contract.json`](../contracts/activity-sdk.contract.json)); a test
(`python/tests/test_docs.py`) fails when this table and the contract disagree.

In Python, `LmsApiError.code` (calls to the LMS) and `ContractError.code` (rules the SDK checks
itself) carry the code. In the browser, `ActivitySdkError.code` does.

## Contract v1 codes

| Code | HTTP | When | What to do |
|---|---|---|---|
| `invalid_request` | 400 | A body or parameter breaks the contract: missing or unknown field (requests refuse unknown fields), wrong type, bad JSON. Your service also answers it when a hook raises `ContractError("invalid_request", ...)`, as for a bad payload. | Fix the caller; `detail` and `errors` name the field. Not retried. |
| `invalid_credential` | 401 | The LMS: unknown client, wrong secret, revoked credential, expired or revoked access token. Your service: unknown or expired `session_token`. | `LmsClient` gets a new token once by itself; if it still fails, check `EVO_LMS_CLIENT_ID` and `EVO_LMS_CLIENT_SECRET`. In the browser, the learner reopens the activity; the draft is kept. |
| `scope_forbidden` | 403 | The credential lacks the scope of the endpoint (`context:read`, `progress:write`, `score:write`). | Ask EVO for a credential with the scope. `evo-activity serve` answers the bundle `internal_error`. |
| `service_suspended` | 403 | The school's service credential is suspended. | Writes stop; the launch turns read only. Contact EVO. |
| `activity_locked` | 403 | The class page asked a ticket for an activity the learner may not open now (access time, sequence, eligibility). | Nothing in your service: the LMS refuses before the bundle loads. |
| `launch_token_not_found` | 404 | Unknown ticket, a ticket of another school, or a changed one. | The learner reopens the activity. |
| `activity_not_in_tenant` | 404 | The activity id is not an activity of your school. | Use `context.activity.id` from verify, not an id from the browser. |
| `learner_not_in_session` | 404 | `launch_session_id` or `learner_id` is not the learner of a verified launch of this activity. | Send the ids of the `ActivityContext` verify returned. |
| `launch_token_consumed` | 409 | The ticket was already verified (single use). | The learner reopens the activity. Do not retry verify. |
| `package_version_revoked` | 409 | EVO revoked the package version the activity runs. | The launch turns read only: show the work, accept no writes. |
| `idempotency_conflict` | 409 | The same `submission_id` came again with a different body. | Make a new `submission_id` for a new submission; resend the same body for a retry. |
| `launch_token_expired` | 410 | The ticket is older than its lifetime (at most 600 seconds). | The learner reopens the activity. |
| `invalid_manifest` | 422 | `manifest.json` breaks a rule of contract v1, or disagrees with the class (`evo-activity check`). | Fix every rule listed; `evo-activity check` lists them all. |
| `type_key_invalid` | 422 | `type_key` does not match `^[a-z][a-z0-9_]*$` or is longer than 20 characters. | Pick a key such as `school_quiz`. |
| `type_key_reserved` | 422 | `type_key` is the key of an activity type EVO LMS already has. | Pick another key. Checked when the package is saved, not by the SDK. |
| `type_not_scored` | 422 | A score was written for a package with `supports_score: false`. | Set `supports_score` and `max_score`, or do not write scores. |
| `score_out_of_range` | 422 | The score is above the activity's `max_score`. | Scale the score to `context.activity.max_score`. The SDK checks it before the call. |
| `upstream_unavailable` | 502 | A server did not answer: the LMS for your service, or your service for the bundle. | Retried: `LmsClient` backs off, the JS SDK keeps a draft and resends it. |
| `internal_error` | 500 | An unexpected failure, or a misconfigured service (such as a credential the LMS refuses). | Read your service's log. |
| `self_approve_forbidden` | 403 | EVO Console: the reviewer approving a package version is the one who submitted it. | Console only; your service never sees it. Another EVO administrator approves. |
| `reason_required` | 422 | EVO Console: a version was returned to the school without a reason. | Console only. Give *Lý do trả lại*. |
| `version_not_submitted` | 409 | EVO Console: approve, return or enable on a version that is not waiting for review (or no approved version to enable). | Console only. Submit the version for review first. |
| `credential_not_found` | 404 | EVO Console: rotate or revoke of a service credential that does not exist for the school. | Console only. Reload the credential list. |
| `credential_revoked` | 409 | EVO Console: rotate of a revoked service credential. | Console only. Issue a new credential. A service that calls with a revoked credential gets `invalid_credential`. |
| `tenant_not_bound` | 409 | EVO Console: the school has no LMS tenant bound for service credentials. | Console only. EVO binds the tenant first. |
| `invalid_scope` | 422 | EVO Console: a credential was asked with a scope outside `context:read`, `progress:write`, `score:write`. | Console only. Pick from those scopes. |
| `permission_denied` | 403 | LMS, school package screen: the signed-in user is not the school's System Admin. | LMS only. Ask a System Admin of the school. |
| `upload_not_found` | 404 | LMS, school package screen: `uploaded_file_id` is not a completed `activity_package` upload of the school. | LMS only. Upload the ZIP again through `/api/upload-sessions/`. |
| `version_not_draft` | 409 | LMS, school package screen: submit of a version that is not *Nháp*. | LMS only. Upload a new version. |
| `review_pending` | 409 | LMS, school package screen: the package already has a version waiting for review. | LMS only. Wait for EVO to approve or return it. |
| `version_not_approved` | 409 | LMS, school package screen: the version to put in use is not approved (or deprecated). | LMS only. Submit it and wait for approval. |
| `no_previous_version` | 409 | LMS, school package screen: rollback with no earlier deprecated version. | LMS only. Nothing to go back to. |
| `invalid_config` | 422 | LMS, class page: an instructor's activity config breaks the package's `config_schema`; `errors` names each field as `config.<path>`. | LMS only. Fix the named fields. |
| `package_not_available` | 409 | LMS, class page and launch: the package is paused by the school or by EVO, has no version in use, or the activity's pinned version is gone. | LMS only. Ask the school's System Admin to turn the package on or put a version in use; a pause by EVO is lifted from Company Console only. |
| `class_ended` | 409 | LMS, class page: the class has ended (completed, closed or cancelled), its content is frozen. | LMS only. Nothing to change. |

## Codes of the browser only

The JS SDK raises these without any answer from a server. They never travel in `evo:error`.

| Code | When |
|---|---|
| `not_embedded` | The bundle is not inside a frame. Open it through the class page (or the dev LMS), not directly. |
| `init_timeout` | No valid `evo:init` came in time: `parentOrigins` does not list the page's origin, or the page sent nothing. |
| `read_only` | A write was asked in a read-only launch. |
| `destroyed` | The SDK instance was destroyed. |
| `invalid_option` | `createActivitySdk` got a bad option, such as an http `serviceBaseUrl` that is not on localhost. |

# Frame protocol, version 1

How an activity bundle running in the LMS iframe talks to the class page that hosts it, and to
the school's service. `@evo-lms/activity-sdk` implements the bundle side; the frame of the LMS
web app (and the mobile webview) implements the page side and follows this document.

Three parties:

- **page**: the LMS class page that embeds the iframe, on the tenant's origin (for example
  `https://school.example.edu`).
- **package**: the activity bundle in the iframe, on its own origin per package and tenant.
- **service**: the backend the school runs (`AbstractActivity` of the Python package). Only the
  service talks to the LMS, with its own credential.

## Envelope

Every message, both ways, is a plain object sent with `window.postMessage`:

```json
{ "v": 1, "type": "evo:init", "payload": { } }
```

- `v` is the protocol version, the number `1`. A receiver ignores a message whose `v` it does not
  know, and any message whose `type` does not start with `evo:` (other libraries share the channel).
- `payload` is always an object, `{}` when empty.
- Adding an optional field to a payload keeps version 1; a receiver ignores fields it does not
  know. Removing a field, changing its type or meaning, or adding a message is version 2.

## Origins

- The package lists the page's origins in `parentOrigins` (exact `scheme://host[:port]`, https, or
  http on localhost). It accepts a message only when `event.source` is its parent window and
  `event.origin` is one of them. The first valid `evo:init` pins that origin: from then on, only
  messages from the pinned origin count, and every message the package sends uses the pinned
  origin as `targetOrigin`. The package never posts to `"*"`.
- The page sends to the package with the package's origin as `targetOrigin` (the origin of
  `frontend_url` of the launch session), and accepts a message only when `event.source` is the
  iframe's `contentWindow` and `event.origin` is that origin.

## Messages

| Message | Direction | Payload | When |
|---|---|---|---|
| `evo:hello` | package to page | `{}` | The SDK listens and waits for `evo:init`. Sent once to each allowed parent origin (only the one that matches `location.ancestorOrigins[0]` when the browser has it). Carries nothing secret. |
| `evo:init` | page to package | `{launch_token, locale, read_only, theme}` | The page sends it on `evo:hello`, and may also send it on the iframe's `load` event; the package takes the first valid one and ignores the rest. |
| `evo:theme` | page to package | `{theme}` | The user switched between light and dark. |
| `evo:read_only` | page to package | `{read_only: true}` | The page learned the launch must stop writing (package version revoked). There is no way back to writable inside one launch. |
| `evo:ready` | package to page | `{}` | The service took the ticket (`/launch` answered). This is the first message after `evo:init` on success: the page hides its loading state (UC CCACT-434 BR003). |
| `evo:resize` | package to page | `{height}` | Height of the bundle's document in CSS pixels, an integer from 0 to 100000. Sent after launch and on every change. The page sets the iframe height. |
| `evo:progress` | package to page | `{progress}` | Integer 0 to 100, for the page's progress bar. Display only. |
| `evo:complete` | package to page | `{}` | The learner finished. Display only. |
| `evo:error` | package to page | `{code, detail?}` | `code` is an error code of contract v1 (`error_codes` in `contracts/activity-sdk.contract.json`); `detail` is at most 500 characters, for logs, never shown as is. |
| `evo:draft` | package to page | `{pending}` | `true` when the package holds writes the service has not taken yet, `false` once they are all sent. The page asks before the learner leaves while it is `true` (BR006). |

`evo:init` payload:

| Field | Type | Meaning |
|---|---|---|
| `launch_token` | string | The `elt1.` ticket from `POST /api/activities/{activity_id}/launch-sessions`. Single use, at most 600 seconds. |
| `locale` | string | UI language, `vi` or `en` (`xx` or `xx-YY`). |
| `read_only` | boolean | `read_only` of the launch session: instructor, learner on hold, or revoked package version. |
| `theme` | string | `light` or `dark`. |

Progress, completion and score that count go from the service to the LMS. `evo:progress` and
`evo:complete` only move the page's display; the page reads the real values from the LMS.

### Error codes the page acts on

| `code` in `evo:error` | Page behaviour (UC CCACT-434) |
|---|---|
| `upstream_unavailable` | Before `evo:ready`: flow A1 (service down, "Retry" by hand). After `evo:ready`: flow A3 banner; the iframe stays. Sent once per outage; `evo:draft {pending: false}` tells it is over. |
| `launch_token_expired`, `launch_token_consumed`, `launch_token_not_found` | Flow A4: offer to reopen, which gets a new ticket and reloads the iframe. |
| `invalid_credential` | After `evo:ready`: the service lost the session (restart, expiry). The draft is kept (`evo:draft {pending: true}`); flow A4, reopen. |
| `service_suspended`, `package_version_revoked` | Flow B3: the package turned itself read only; show the revoked message. |
| `invalid_request` | The page sent a bad `evo:init`; a bug of the page. |
| any other code | A generic message that names the school as the operator (BR008). |

## Sequence

```mermaid
sequenceDiagram
  participant P as page
  participant F as package (SDK)
  participant S as school's service
  participant L as LMS
  P->>L: POST /api/activities/{id}/launch-sessions
  L-->>P: launch_token, frontend_url, read_only
  P->>F: load iframe at frontend_url (no ticket in the URL)
  F->>P: evo:hello
  P->>F: evo:init {launch_token, locale, read_only, theme}
  F->>S: POST /launch {launch_token}
  S->>L: POST /api/activity-sdk/v1/launch-sessions/verify
  L-->>S: ActivityContextOut (ticket consumed)
  S-->>F: session_token, context, state, progress
  F->>P: evo:ready, evo:resize
  F->>S: PUT /state, POST /submit (Bearer session_token)
  S->>L: PUT progress, PUT score
  F->>P: evo:progress, evo:complete (display)
```

## Routes of the school's service

The SDK calls the service at `serviceBaseUrl` (https) plus these paths, with JSON bodies,
`credentials: "omit"` and `referrerPolicy: "no-referrer"`. The service must answer CORS for the
package's origin. `evo-activity serve` of the Python package serves them.

| Route | Request | Answer 200 |
|---|---|---|
| `POST /launch` | `{launch_token}`, no `Authorization` | `{session_token, context, state?, progress?}`: `context` is `ActivityContextOut` of contract v1 as verify returned it; `session_token` is an opaque token the service issues and checks on the next calls; `state` and `progress` come from `on_launch`. |
| `PUT /state` | `{state, progress?}` with `Authorization: Bearer <session_token>` | any JSON object |
| `POST /submit` | `{submission_id, payload, submitted_at}` with `Authorization: Bearer <session_token>` | `SubmitResult`: `{progress, completed?, state?}`, optional extra fields such as `score` |

An error answer is `ActivitySdkErrorOut` of the contract: `{code, detail, errors?}` with a code
of `error_codes`. A network failure, a timeout, a 5xx, 408 or 429 counts as
`upstream_unavailable` and is retried; any other error is final for that write.

`submission_id` is a UUID the SDK makes once per submission and keeps when it resends it, so the
service must give the same result for the same `submission_id`.

## Ticket and storage rules

- The ticket arrives only in `evo:init`. The SDK sends it once, in the body of `POST /launch` to
  the service, then drops it. It never goes into a URL, a log, a `postMessage`, or storage.
- The SDK never reads `document.cookie`, never touches the page's window (`parent.document`,
  `parent.localStorage`, `window.top`), and calls the service without cookies.
- Writes the service did not take are kept as a draft in `localStorage` of the package's own
  origin, under `evo-activity-sdk:v1:draft:<activity_id>:<learner_id>` (ids read from the ticket's
  claims), and resent after the next successful call, on the browser's `online` event, on a
  backoff timer (2, 4, 8, 16, then every 30 seconds), and at the next launch. The draft holds the
  bodies only, never the ticket or the session token. At the next launch an unsent state is
  handed to the app as `session.state` instead of the state `/launch` returned, so the app shows it and does not overwrite it. After
  `invalid_credential` the draft is kept and nothing is sent until the next launch; while the
  launch is read only nothing is sent. Any other write refused for good is dropped; after
  `service_suspended` or `package_version_revoked` the whole draft is dropped and the launch turns
  read only.

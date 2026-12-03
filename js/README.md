# @evo-lms/activity-sdk

Library for the frontend bundle of an EVO LMS learning activity. The LMS loads the bundle in a
sandboxed iframe on the package's own origin; the library does the handshake with the class page,
hands the launch ticket to your school's service, saves and submits through that service, keeps
a draft when the service is down, reports the height of the bundle and follows the light or dark
theme of the LMS.

The bundle never calls the LMS. The wire protocol is in [PROTOCOL.md](PROTOCOL.md).

## Use

```js
import { createActivitySdk } from "@evo-lms/activity-sdk";

const sdk = createActivitySdk({
  // Origins of the LMS class pages that may host this bundle.
  parentOrigins: ["https://school.example.edu"],
  // Your service (AbstractActivity of the Python package).
  serviceBaseUrl: "https://activity.school.example.edu/flashcards",
});

const session = await sdk.start();
// session.context: ActivityContextOut of contract v1 (activity, learner, course_class, attempt)
// session.state, session.progress: what on_launch returned, or the draft state an earlier
//   launch could not send (then session.restoredDraft is true): show this one
// session.locale, session.theme, session.readOnly

session.on("theme", (theme) => render(theme));
session.on("readonly", () => disableEditing());

await session.saveState({ seen: 2 }, { progress: 40 });
const { status, result } = await session.submit({ seen: 3, right: 3 });
```

`saveState` and `submit` resolve with `{status: "saved", result}`, or `{status: "pending"}` when
the service did not answer: the write is kept in the bundle's own `localStorage` and resent once
the service is back (`session.flush()` tries now). They reject with an `ActivitySdkError` whose
`code` is a contract v1 error code (or `read_only` in a read-only launch).

When the service answers `invalid_credential` (it restarted or the session expired), the SDK keeps
the draft, stops sending and tells the page, which offers to reopen the activity. The next launch
puts the unsent state back into `session.state` (`session.restoredDraft` is `true`) and resends
it, so the learner's work is not lost.

| Option | Default | Meaning |
|---|---|---|
| `parentOrigins` | required | Exact origins of the class page. |
| `serviceBaseUrl` | required | https URL of your service (http only on localhost). |
| `initTimeoutMs` | 20000 | How long `start()` waits for `evo:init`. |
| `requestTimeoutMs` | 15000 | Timeout of each call to your service. |
| `applyTheme` | `true` | Sets `data-evo-theme` and `color-scheme` on `<html>`. |
| `autoResize` | `true` | Reports the height of `<html>` on each layout change. Do not give `<html>` a height of 100%. |
| `storage` | own `localStorage` | Where the draft lives; `null` keeps it in memory. |

Other calls: `session.reportProgress(n)`, `session.complete()`, `session.reportError(code, detail)`
and `session.resize(height)` post display messages to the page; `session.destroy()` stops
listening.

## Test

```sh
yarn test   # Node 20 or later, no dependencies
```

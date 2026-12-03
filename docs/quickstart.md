# Quickstart: your first EVO LMS activity

From an empty directory to an activity that runs in a class page, scores a learner and writes the
score to the LMS. Steps 1 to 6 run on your machine against the **dev LMS**, a local stand-in for
EVO LMS shipped in this repository; they take about 20 minutes. Steps 7 to 9 happen on EVO's
side and are not all available yet: each says what exists today.

An activity has three parts:

```text
LMS class page ──evo:init (ticket)──> frontend bundle ──/launch, /state, /submit──> your service ──> LMS
  (EVO)                                (iframe, your JS)                             (your Python)     (progress, score)
```

- the **frontend bundle**: static files the LMS shows in a sandboxed iframe. It uses
  `@evo-lms/activity-sdk` and never calls the LMS.
- the **service**: a small HTTP server your school runs, built on `evo-lms-activity-sdk`. It
  receives the launch ticket from the bundle, checks it with the LMS, and writes progress and
  scores with its own credential.
- the **manifest**: `manifest.json`, which tells the LMS what the activity is.

A complete version of what you build here is in [`examples/quiz`](../examples/quiz). Error codes
are in [error-codes.md](error-codes.md).

## 0. What you need

- Python 3.10 or later, Node.js 20 or later, git.
- A shell (the commands below are for Linux or macOS; on Windows use WSL).
- Free ports 8000 (your service), 9000 and 9001 (the dev LMS).

Neither package is on PyPI or npm yet: you install both from a clone of this repository.

```sh
mkdir activity-dev && cd activity-dev
git clone https://github.com/maycuatroi1/evo-lms-activity-sdk.git
python3 -m venv .venv && . .venv/bin/activate
pip install ./evo-lms-activity-sdk/python
evo-activity --help
```

## 1. Create the service project

```sh
evo-activity init demo
cd demo
```

`init` writes a working sample: `activity.py` (the activity), `manifest.json`, a `Dockerfile`,
`.env.example`, `requirements.txt` and a README. The name gives the `type_key` (`demo`); pass
`--type-key school_demo` to choose it. A `type_key` is at most 20 characters of `a-z`, `0-9` and
`_`, starts with a letter, and must not be the key of a type EVO LMS already has (the LMS
checks that on upload: prefer a key with your school's prefix).

## 2. Write the activity class

Open `activity.py`; there is nothing to change for this quickstart. The activity is a subclass of `AbstractActivity` with these hooks:

| Hook | Called | Returns |
|---|---|---|
| `config_schema(self)` | when the manifest is checked | the JSON Schema of the form the instructor fills in |
| `on_launch(self, context)` | once per launch, after the LMS verified the ticket | `LaunchState(state=..., progress=...)`: what the bundle shows first |
| `on_submit(self, submission, context)` | on each `POST /submit` of the bundle | `SubmitResult(progress, completed, state)` |
| `grade(self, submission, context)` | after `on_submit`, when the submission completes a scored activity | `Grade(score, feedback)`, `score` at most `max_score` |
| `on_teardown(self, event)` | not called yet: needs the LMS webhook (plan step 16) | nothing |

`context` is an `ActivityContext`: `context.activity.config` is what the instructor saved,
`context.activity.max_score` the maximum score, `context.learner.id` a pseudonymous learner id
(stable per package and learner; it is not the LMS user id), `context.read_only` true when the
learner may only look.

The sample counts answers to 5 questions (the instructor can set another number): the bundle
sends `{"answered": 5, "correct": 4}`, `on_submit` turns it into progress (100%) and completion,
and `grade` scales `correct` to `max_score` (8.00 of 10). `grade` runs only once the submission
completes the activity: with 3 of 5 answered, the learner gets progress 60% and no score yet. Two rules for your own code:

- The same `submission_id` must give the same result: the browser resends a submission it is not
  sure arrived.
- Mark the work in the service, not in the browser, when the score matters: the learner controls
  the browser. [`examples/quiz`](../examples/quiz/activity.py) keeps the answer key in the service
  and sends the bundle the questions only.

To refuse a bad payload, raise `ContractError("invalid_request", "why")`: the bundle gets a 400
with that code.

## 3. Declare the manifest

`manifest.json` describes the package to the LMS:

| Field | Meaning |
|---|---|
| `contract_version` | `"1"` |
| `type_key` | the activity type, as above; it cannot change once a version is approved |
| `version` | semver, `0.1.0`; each new upload must be higher than the last |
| `label_vi`, `label_en` | the type's name in the LMS, Vietnamese with full diacritics, and English |
| `config_schema` | the same schema `config_schema()` returns |
| `payload_schema` | JSON Schema of what the bundle submits (the LMS reviewer reads it; the service checks the payload itself) |
| `supports_progress`, `supports_score` | whether the activity reports progress and scores |
| `max_score` | required when `supports_score` is true: a positive number, 2 decimals at most |
| `service_base_url` | the https URL of your service in production |
| `frontend_entry` | the bundle's entry file, `index.html` by default |
| `webhook_url` | optional; the LMS does not send webhooks yet |

Never put a secret, a key or a school id in the manifest: `client_secret`, `private_key`,
`webhook_secret`, `university_id` and `owner_university_id` are refused outright.

Check it:

```sh
evo-activity check            # OK: manifest.json (demo 0.1.0) matches activity:Activity
evo-activity config-schema    # prints the schema of the class, to paste into the manifest
```

`check` lists every broken rule at once, including a `config_schema` or `supports_score` that
disagrees with the class.

## 4. Run the service

The service needs the LMS address and a credential. Locally, the dev LMS of step 6 plays the LMS
with the fixed development credential `dev-client` / `dev-secret`, which opens nothing else.

```sh
export EVO_LMS_BASE_URL=http://127.0.0.1:9000
export EVO_LMS_CLIENT_ID=dev-client
export EVO_LMS_CLIENT_SECRET=dev-secret
# The origin the bundle is served from: the browser refuses the service's answers otherwise.
export EVO_ACTIVITY_CORS_ORIGINS=http://127.0.0.1:9001
evo-activity serve
```

It prints `evo-activity: serving demo 0.1.0 on http://127.0.0.1:8000`. In another terminal,
`curl http://127.0.0.1:8000/healthz` answers `{"status": "ok", ...}`. `serve` checks the manifest
first and stops with exit status 2 and every broken rule listed when it is wrong. The routes it
serves to the bundle are in the [Python README](../python/README.md#the-evo-activity-command).

Leave it running.

## 5. Write and package the frontend

Open a second terminal, go to `demo/` and activate the venv again:

```sh
cd activity-dev/demo
. ../.venv/bin/activate
mkdir frontend
```

Create `frontend/index.html`:

```html
<!doctype html>
<html lang="vi">
  <head><meta charset="utf-8" /><title>Demo</title></head>
  <body>
    <p id="intro">Đang mở...</p>
    <label>Số câu đã làm <input id="answered" type="number" min="0" value="0" /></label>
    <label>Số câu đúng <input id="correct" type="number" min="0" value="0" /></label>
    <button id="submit" type="button">Nộp bài</button>
    <p id="result" role="status"></p>
    <script type="module" src="app.js"></script>
  </body>
</html>
```

and `frontend/app.js`:

```js
import { createActivitySdk } from "./vendor/activity-sdk/index.js";
import config from "./config.js"; // written by build.mjs

const $ = (id) => document.getElementById(id);
const sdk = createActivitySdk({ parentOrigins: config.parentOrigins, serviceBaseUrl: config.serviceBaseUrl });

try {
  const session = await sdk.start(); // handshake with the page, then POST /launch to your service
  $("intro").textContent = `Bài có ${session.state.questions} câu.`;
  $("submit").disabled = session.readOnly;
  $("submit").addEventListener("click", async () => {
    const payload = { answered: Number($("answered").value), correct: Number($("correct").value) };
    try {
      const outcome = await session.submit(payload); // POST /submit; resent later if the service is down
      $("result").textContent = outcome.status === "pending"
        ? "Chưa gửi được, sẽ tự gửi lại."
        : `Tiến độ ${outcome.result.progress}%, điểm ${outcome.result.score ?? "-"}`;
    } catch (error) {
      $("result").textContent = `Lỗi: ${error.code}`; // a code of docs/error-codes.md
    }
  });
} catch (error) {
  $("intro").textContent = `Không mở được: ${error.code}`;
}
```

The bundle is static files: the page, your script, the SDK (plain ES modules, no build tool
needed), a `config.js` with the page origins and the service URL, and `manifest.json` at the
root. The example's `build.mjs` (Node, no dependencies) puts them together; copy it next to your
`manifest.json`:

```sh
cp ../evo-lms-activity-sdk/examples/quiz/build.mjs .
node build.mjs --sdk ../evo-lms-activity-sdk/js/src \
  --service-url http://127.0.0.1:8000 --parent-origin http://127.0.0.1:9000
```

It prints `Built demo 0.1.0 in .../demo/dist (11 files)`: `build.mjs` takes `frontend/` and
`manifest.json` from its own directory and writes the bundle to `dist/`. `--parent-origin` is the origin of the class page that may host
the bundle: the SDK ignores messages from any other origin. `--service-url` is where the bundle
calls your service; http is allowed on `localhost` and `127.0.0.1` only. `build.mjs --zip FILE`
also writes the bundle as a zip, `index.html` and `manifest.json` at its root.

## 6. Try it in the dev LMS

In the second terminal (in `demo/`, venv active):

```sh
python ../evo-lms-activity-sdk/examples/dev-lms/dev_lms.py --bundle dist
```

It prints four lines, `dev-lms: LMS API ...`, `class page ...`, `bundle ...` and `credential ...`,
and keeps running. It serves the LMS endpoints and a class page on `http://127.0.0.1:9000/`, and the bundle on
`http://127.0.0.1:9001/`, a second origin as in the LMS. Open http://127.0.0.1:9000/ in a browser.
The class page loads the bundle in a sandboxed iframe, mints a launch ticket and hands it over
with `evo:init`; the bundle passes it to your service, which verifies it at the dev LMS. The
bundle shows "Bài có 5 câu.". Fill in 5 answered and 4 correct and press **Nộp bài**: the bundle
shows `Tiến độ 100%, điểm 8.00`, and the right panel shows the messages the bundle posted to the
page (`evo:hello`, `evo:ready`, `evo:progress`, `evo:complete`) and the progress and score your
service wrote to the LMS. With fewer answers than questions you get progress and no score, as in
step 2.

**Mở lại (vé mới)** starts a new launch with a new ticket. To launch read only, as an instructor
would, tick **Chỉ xem (giảng viên)** and press **Mở lại (vé mới)**: **Nộp bài** is then disabled.

The browser console may warn that an iframe with both `allow-scripts` and `allow-same-origin` can
escape its sandbox. The LMS uses the same sandbox, so the bundle can keep its draft in its own
storage; it is safe because the bundle runs on another origin than the page.

`--config FILE` passes the activity's config as an instructor would have saved it (a JSON file
that matches `config_schema`), for example `{"questions": 3}`. Scores are rounded down to 2
decimals: 2 right of 3 gives 6.66.

Everything is in memory: restarting the service loses its launch sessions (the bundle then gets
`invalid_credential` and offers to reopen), and restarting the dev LMS loses everything.

The dev LMS checks the shape of what your service sends and the score against `max_score`. It
does not check the LMS's permissions or the activity's access rules, and its ids are random at
each start. The real LMS is the reference.

## 7. Run the service in production

The project's `Dockerfile` runs `evo-activity serve` as a non-root user on port 8000 with a health
check on `/healthz`:

```sh
cp .env.example .env   # then fill in the values; .env stays out of git and the image
docker build -t demo-activity .
docker run --env-file .env -p 8000:8000 demo-activity
```

Put it behind https at the `service_base_url` of the manifest. Sessions live in the memory of one
process: run one process, or route each learner to the same one. Keep `EVO_LMS_CLIENT_SECRET` in
your secret store, never in the image, the repository or `.env.example`.

Build the bundle for production with the real URLs:

```sh
node build.mjs --sdk ../evo-lms-activity-sdk/js/src \
  --service-url https://demo.activity.your-school.example \
  --parent-origin https://your-school.example \
  --zip demo-0.1.0.zip
```

## 8. Get a credential and register the package (EVO side)

What follows is EVO's process and screens as they are today. Parts of it are still being built;
each item says which.

**Service credential.** An EVO administrator issues it in the EVO Console, page **Activity
service credentials** (`/activity-services`): button **Cấp credential**, then *Tên dịch vụ* and
the *Scope* (`context:read`, `progress:write`, `score:write`). The secret is shown once; the
school copies it into its secret store. The same page rotates (**Xoay secret**) and revokes
(**Thu hồi**) it and shows the last call. *Not available yet:* the page and the LMS endpoints behind it (plan
step 41) are built, but connecting them is plan step 35, still in progress; where the LMS does
not answer, the page shows "LMS chưa cung cấp endpoint quản trị credential". Until step 35 is
done, a credential is issued by EVO's engineers on request.

**Upload the package.** The school's LMS administrator uploads the bundle (the zip of step 7) and
its manifest on the LMS administration screen. The LMS checks the manifest with the same rules as
`evo-activity check`, plus a unique `type_key` and a higher `version`. *Not available yet:* that
screen is plan step 32, and the LMS endpoint to upload a version and send it for review is not
built either.

**Review.** An EVO administrator reviews the version in the EVO Console, page **Extension
activity packages** (`/activity-packages`, title "Gói hoạt động mở rộng"): the package list per
school, then the package with its manifest and the result of the manifest checks; **Duyệt**
approves, **Trả lại** returns it to the school with a reason (*Lý do trả lại*), and
**Bật cho trường** / **Tạm tắt gói** turns the type on or off for the school. A version moves
*Nháp*, *Chờ duyệt*, *Đã duyệt*, *Đang dùng*. A revoked version (*Thu hồi*) makes every running
launch read only (`package_version_revoked`). The page (plan step 34) reads the packages from LMS endpoints of plan step 41. *Not available
yet:* with no upload (plan step 32) there is no version to review, and the page shows the
*Thu hồi* status but has no action to revoke a version.

## 9. Add the activity to a class

Once the type is on for the school, an instructor adds an activity of the new type to a class and
fills in its configuration form, which the LMS draws from `config_schema`; the learner then opens
it from the class like any activity, in the sandboxed frame of the LMS (built in plan step 31).
*Not available yet:* the instructor's screen to add and configure an activity of a school
package is not built. The LMS has the package model (plan step 41), but with no upload and no such
screen, an activity of a package is set up by EVO's engineers, so a school cannot do this step by
itself yet. The first full run on EVO's test environment (credential, upload, review, class,
learner) is plan step 38.

## When something goes wrong

| Symptom | Cause |
|---|---|
| The bundle shows `init_timeout` | `--parent-origin` does not match the page's origin exactly (scheme, host, port). Rebuild. |
| The bundle shows `not_embedded` | The bundle was opened directly; open the class page instead. |
| The browser console says CORS refused the call | `EVO_ACTIVITY_CORS_ORIGINS` is not the bundle's origin (`http://127.0.0.1:9001` locally). |
| `upstream_unavailable` in the bundle | Your service is not running or not at `--service-url`. |
| `evo-activity serve` stops with exit status 2 | The manifest or the environment is wrong; the message lists each rule. |
| `internal_error` on `/launch` | The LMS refused your service's credential; check `EVO_LMS_*` and the service log. |
| `launch_token_consumed` | A launch ticket is single use: reopen the activity for a new one. |

Every code: [error-codes.md](error-codes.md).

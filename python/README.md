# evo-lms-activity-sdk (Python)

Backend base for a learning activity service: subclass `AbstractActivity`, override its hooks,
and the lifecycle methods check every result against contract v1
(`contracts/activity-sdk.contract.json`) before anything reaches the LMS. `LmsClient` calls the
LMS. The `evo-activity` command scaffolds a service project and serves it over HTTP.

Types are standard-library frozen dataclasses with full type hints, checked when built. The
package has no runtime dependency, so your service keeps its own web framework and pydantic
version.

## Hooks

| Hook | Signature | Required |
|---|---|---|
| `config_schema` | `(self) -> JsonSchema` | yes |
| `on_launch` | `(self, context: ActivityContext) -> LaunchState` | yes |
| `on_submit` | `(self, submission: Submission, context: ActivityContext) -> SubmitResult` | yes |
| `grade` | `(self, submission: Submission, context: ActivityContext) -> Grade` | when `supports_score` (default `True`) |
| `on_teardown` | `(self, event: TeardownEvent) -> None` | no, no-op by default |

A class that leaves a required hook out cannot be instantiated: `MissingHookError` (a `TypeError`)
names each missing hook.

Call the lifecycle methods, not the hooks: `describe_config()`, `launch(context)`,
`submit(submission, context)` (runs `grade` when the submission completes a graded activity and
checks the score against `max_score`), `teardown(event)`. A broken rule raises `ContractError`
with the contract's error code, such as `score_out_of_range`.

`grade` returns `Grade(score, feedback)`, the part of `ScoreIn` the activity decides: `score` is a
`Decimal` >= 0 with at most 7 digits, 2 after the point, `feedback` at most 5000 characters.
`Grade.to_score_in(launch_session_id=..., learner_id=..., submission_id=...)` gives the body of
`PUT /api/activity-sdk/v1/activities/{activity_id}/score`.

`on_submit` and `grade` must give the same result for the same `submission_id`: the JS SDK sends
a saved draft again once your service is back after an outage.

## Example

```python
from evo_lms_activity_sdk import (
    AbstractActivity, ActivityContext, Grade, JsonSchema, LaunchState, Submission, SubmitResult,
)


class Flashcards(AbstractActivity):
    def config_schema(self) -> JsonSchema:
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {"cards": {"type": "integer", "minimum": 1}},
            "required": ["cards"],
        }

    def on_launch(self, context: ActivityContext) -> LaunchState:
        return LaunchState(state={"cards": context.activity.config["cards"]})

    def on_submit(self, submission: Submission, context: ActivityContext) -> SubmitResult:
        seen = submission.payload["seen"]
        total = context.activity.config["cards"]
        return SubmitResult(progress=seen * 100 // total, completed=seen >= total)

    def grade(self, submission: Submission, context: ActivityContext) -> Grade:
        return Grade(score=submission.payload["right"], feedback="Well done")
```

## LMS client

`LmsClient` wraps the SDK endpoints of the LMS under `/api/activity-sdk/v1`:

| Method | Endpoint | Scope |
|---|---|---|
| `verify_launch(launch_token)` | `POST /launch-sessions/verify` | `context:read` |
| `get_context(activity_id, launch_session_id)` | `GET /activities/{id}/context` | `context:read` |
| `put_progress(activity_id, launch_session_id=, learner_id=, progress=, completed=)` | `PUT /activities/{id}/progress` | `progress:write` |
| `put_score(activity_id, grade, launch_session_id=, learner_id=, submission_id=)` | `PUT /activities/{id}/score` | `score:write` |

It trades the client credentials for an access token on `POST /token`, keeps the token, fetches a
new one 30 seconds before it expires, and fetches one again once when the LMS answers
`invalid_credential`. Connection errors and the answers 429, 502, 503 and 504 are retried with
exponential backoff (`Retry-After` wins when present); `verify_launch` is not retried, because a
launch ticket is single use. Redirects are not followed, so the secret and the token never go to
another host. Any other failure raises `LmsApiError`, whose `code` is the stable
error code of the contract (`launch_token_consumed`, `score_out_of_range`, ...): branch on it.

Configuration comes from the environment:

| Variable | Required | Meaning |
|---|---|---|
| `EVO_LMS_BASE_URL` | yes | LMS origin, such as `https://lms.example.com` |
| `EVO_LMS_CLIENT_ID` | yes | client id of the service credential |
| `EVO_LMS_CLIENT_SECRET` | yes | its secret; keep it in your secret store |
| `EVO_LMS_SCOPE` | no | space-separated scopes to ask for; default all of the credential |
| `EVO_LMS_TIMEOUT_SECONDS` | no | timeout of one request, default 10 |
| `EVO_LMS_MAX_RETRIES` | no | retries after the first try, default 3 |

The secret and the access token never reach a log line, an exception message or `repr`.

```python
from evo_lms_activity_sdk import Grade, LmsApiError, LmsClient, Submission

lms = LmsClient.from_env()
context = lms.verify_launch(launch_token)  # the ticket the frontend bundle passed on
activity = Flashcards()
outcome = activity.submit(Submission(submission_id=submission_id, payload=payload), context)
ids = {"launch_session_id": context.launch_session_id, "learner_id": context.learner.id}
lms.put_progress(
    context.activity.id, **ids,
    progress=outcome.result.progress, completed=outcome.result.completed,
)
if outcome.grade is not None:
    try:
        lms.put_score(context.activity.id, outcome.grade, **ids, submission_id=submission_id)
    except LmsApiError as exc:
        if exc.code != "package_version_revoked":
            raise
```

## The `evo-activity` command

```sh
evo-activity init demo   # sample project: activity.py, manifest.json, Dockerfile, .env.example
cd demo
export EVO_LMS_BASE_URL=https://lms.example.com EVO_LMS_CLIENT_ID=... EVO_LMS_CLIENT_SECRET=...
evo-activity serve       # http://127.0.0.1:8000
```

| Command | What it does |
|---|---|
| `init NAME [--type-key KEY]` | Writes a sample project in the new directory `NAME`; `type_key` comes from the name. |
| `check` | Loads the activity class and checks `manifest.json` against contract v1 and against the class. |
| `config-schema` | Prints the `config_schema` the class returns, to paste into the manifest. |
| `serve [--host] [--port] [--cors-origin]` | Runs `check`, then serves the routes below. |

The activity class is `--app MODULE[:CLASS]` (env `EVO_ACTIVITY_APP`), by default the one
`AbstractActivity` subclass of `activity.py` in the current directory.

`serve` stops with exit status 2 and lists every broken rule when the manifest is wrong: a
missing, unknown or forbidden field (`client_secret`, `university_id`, ...), a bad `type_key`,
`version`, label, schema, `max_score` or URL, or a manifest that disagrees with the class
(`supports_score`, `config_schema`). It also stops when an `EVO_LMS_*` variable is missing. Then it
serves the routes of [`js/PROTOCOL.md`](../js/PROTOCOL.md):

| Route | Request | Answer 200 |
|---|---|---|
| `POST /launch` | `{launch_token}` | `{session_token, context, state, progress}`: verifies the ticket at the LMS once, runs `on_launch` |
| `PUT /state` | `{state, progress?}`, `Authorization: Bearer <session_token>` | `{saved: true, progress}` |
| `POST /submit` | `{submission_id, payload, submitted_at?}`, bearer | `{progress, completed, state, score?, feedback?}`: runs `submit`, writes progress and score to the LMS |
| `GET /healthz` | | `{status: "ok", type_key, version}` |

Errors answer `{code, detail, errors}` with a contract code: the LMS's own code is passed on
(`launch_token_consumed`, `package_version_revoked`, ...), an unknown or expired session answers
`invalid_credential`, a resent `submission_id` of the same learner and activity gets its first
answer, also from a later launch, for as long as a session lasts, and a different body under the
same id answers `idempotency_conflict`. A bad `Content-Length` answers 400, and a connection
silent for 30 seconds is dropped. After `package_version_revoked` or `service_suspended`
the session accepts no more writes. `PUT /state` keeps the state in the service; progress that
counts reaches the LMS from `/submit`.

| Variable | Default | Meaning |
|---|---|---|
| `EVO_ACTIVITY_HOST`, `EVO_ACTIVITY_PORT` | `127.0.0.1`, `8000` | where to listen |
| `EVO_ACTIVITY_CORS_ORIGINS` | none | origin(s) of the frontend bundle, space or comma separated, `*` for any |
| `EVO_ACTIVITY_SESSION_TTL_SECONDS` | `14400` | lifetime of a launch session |

Sessions live in the memory of one process: run one process per activity, or route a learner to
the same one. The launch ticket, the session token and the LMS credential never reach a log line.
`ActivityService.handle(method, path, headers, body)` holds the logic without `http.server`, to
mount in another web framework. The project's `Dockerfile` runs `evo-activity serve` as a non-root
user on port 8000 with a health check on `/healthz`.

## Test

```sh
pip install -e '.[test]'
pytest -q
```

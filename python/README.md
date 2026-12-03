# evo-lms-activity-sdk (Python)

Backend base for a learning activity service: subclass `AbstractActivity`, override its hooks,
and the lifecycle methods check every result against contract v1
(`contracts/activity-sdk.contract.json`) before anything reaches the LMS. The LMS client and the
`evo-activity` command land in later releases.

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

## Test

```sh
pip install -e '.[test]'
pytest -q
```

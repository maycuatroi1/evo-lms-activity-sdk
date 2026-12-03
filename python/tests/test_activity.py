from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import pytest
from conftest import context_dict

from evo_lms_activity_sdk import (
    AbstractActivity,
    ActivityContext,
    ContractError,
    Grade,
    HookResultError,
    JsonSchema,
    LaunchState,
    MissingHookError,
    ReadOnlyLaunchError,
    Submission,
    SubmitResult,
    TeardownEvent,
)


class Flashcards(AbstractActivity):
    def __init__(self) -> None:
        self.torn_down: list[TeardownEvent] = []

    def config_schema(self) -> JsonSchema:
        return {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "type": "object",
            "properties": {"cards": {"type": "integer", "minimum": 1}},
            "required": ["cards"],
        }

    def on_launch(self, context: ActivityContext) -> LaunchState:
        return LaunchState(state={"cards": context.activity.config["cards"], "seen": 0})

    def on_submit(self, submission: Submission, context: ActivityContext) -> SubmitResult:
        seen = submission.payload["seen"]
        total = context.activity.config["cards"]
        return SubmitResult(progress=seen * 100 // total, completed=seen >= total)

    def grade(self, submission: Submission, context: ActivityContext) -> Grade:
        return Grade(score=submission.payload["right"], feedback="Tốt lắm")

    def on_teardown(self, event: TeardownEvent) -> None:
        self.torn_down.append(event)


def make_context(**overrides: Any) -> ActivityContext:
    return ActivityContext.from_dict(context_dict(**overrides))


def make_submission(**payload: Any) -> Submission:
    return Submission(submission_id=uuid.uuid4(), payload=payload)


# --- Missing hooks -----------------------------------------------------------------------------


def test_missing_hooks_are_named():
    class Half(AbstractActivity):
        def config_schema(self) -> JsonSchema:
            return {"type": "object"}

    with pytest.raises(MissingHookError) as caught:
        Half()
    assert caught.value.hooks == ("on_launch", "on_submit", "grade")
    message = str(caught.value)
    assert "Half" in message
    assert "on_launch, on_submit, grade" in message
    assert "config_schema" not in message
    # A TypeError too, as Python raises for an abstract class.
    assert isinstance(caught.value, TypeError)


def test_base_class_cannot_be_instantiated():
    with pytest.raises(MissingHookError) as caught:
        AbstractActivity()
    assert caught.value.hooks == ("config_schema", "on_launch", "on_submit", "grade")


def test_grade_not_required_without_score():
    class Survey(AbstractActivity):
        supports_score = False

        def config_schema(self) -> JsonSchema:
            return {"type": "object"}

        def on_launch(self, context: ActivityContext) -> LaunchState:
            return LaunchState()

        def on_submit(self, submission: Submission, context: ActivityContext) -> SubmitResult:
            self.submitted += 1
            return SubmitResult(progress=100, completed=True)

    activity = Survey()
    activity.submitted = 0
    outcome = activity.submit(make_submission(), make_context(activity={"is_graded": False}))
    assert outcome.grade is None
    # Graded by the LMS but no score support: the LMS would answer type_not_scored.
    with pytest.raises(ContractError) as caught:
        activity.submit(make_submission(), make_context())
    assert caught.value.code == "type_not_scored"
    # Refused before on_submit: the service stored nothing for the refused submission.
    assert activity.submitted == 1


def test_on_teardown_is_optional():
    class NoTeardown(Flashcards):
        on_teardown = AbstractActivity.on_teardown

    assert NoTeardown.missing_hooks() == ()
    NoTeardown().teardown(
        TeardownEvent(
            event_id=uuid.uuid4(),
            event_type="activity.deleted",
            occurred_at="2026-12-03T06:00:00Z",
            type_key="flashcard",
            package_version="1.2.0",
            activity_id=uuid.uuid4(),
        )
    )


def test_intermediate_base_can_leave_hooks_to_subclasses():
    class SchoolBase(AbstractActivity):
        def config_schema(self) -> JsonSchema:
            return {"type": "object"}

    class Quiz(SchoolBase, Flashcards):
        pass

    assert SchoolBase.missing_hooks() == ("on_launch", "on_submit", "grade")
    assert Quiz.missing_hooks() == ()
    Quiz()


# --- Lifecycle ---------------------------------------------------------------------------------


def test_describe_config_returns_schema():
    schema = Flashcards().describe_config()
    assert schema["required"] == ["cards"]


@pytest.mark.parametrize(
    "schema",
    [
        {"$schema": "http://json-schema.org/draft-07/schema#", "type": "object"},
        {"type": "array"},
    ],
)
def test_describe_config_rejects_wrong_schema(schema):
    class Bad(Flashcards):
        def config_schema(self) -> JsonSchema:
            return schema

    with pytest.raises(ContractError) as caught:
        Bad().describe_config()
    assert caught.value.code == "invalid_manifest"


def test_launch_builds_state():
    state = Flashcards().launch(make_context())
    assert state == LaunchState(state={"cards": 10, "seen": 0}, progress=0)


def test_submit_in_progress_does_not_grade():
    outcome = Flashcards().submit(make_submission(seen=4, right=4), make_context())
    assert outcome.result.progress == 40
    assert outcome.result.completed is False
    assert outcome.grade is None


def test_submit_completed_grades():
    outcome = Flashcards().submit(make_submission(seen=10, right=8.5), make_context())
    assert outcome.result.completed is True
    assert outcome.grade == Grade(score=Decimal("8.50"), feedback="Tốt lắm")


def test_submit_ungraded_activity_skips_grade():
    context = make_context(activity={"is_graded": False, "max_score": None})
    outcome = Flashcards().submit(make_submission(seen=10, right=10), context)
    assert outcome.grade is None


def test_submit_above_max_score_is_score_out_of_range():
    with pytest.raises(ContractError) as caught:
        Flashcards().submit(make_submission(seen=10, right=11), make_context())
    assert caught.value.code == "score_out_of_range"
    assert caught.value.status == 422


def test_submit_read_only_launch_is_refused():
    with pytest.raises(ReadOnlyLaunchError):
        Flashcards().submit(make_submission(seen=1, right=1), make_context(read_only=True))


@pytest.mark.parametrize(
    "hook, bad, lifecycle",
    [
        ("on_launch", {"seen": 0}, "launch"),
        ("on_submit", {"progress": 10}, "submit"),
        ("grade", 9, "submit"),
        ("config_schema", "object", "describe_config"),
    ],
)
def test_wrong_hook_result_names_the_hook(hook, bad, lifecycle):
    Bad = type("Bad", (Flashcards,), {hook: lambda self, *args: bad})
    activity = Bad()
    args = {
        "launch": (make_context(),),
        "submit": (make_submission(seen=10, right=1), make_context()),
        "describe_config": (),
    }[lifecycle]
    with pytest.raises(HookResultError) as caught:
        getattr(activity, lifecycle)(*args)
    assert caught.value.hook == hook
    assert f"Bad.{hook} must return" in str(caught.value)


def test_teardown_reaches_hook():
    activity = Flashcards()
    event = TeardownEvent.from_dict(
        {
            "event_id": str(uuid.uuid4()),
            "event_type": "course_class.closed",
            "occurred_at": "2026-12-03T06:00:00+00:00",
            "type_key": "flashcard",
            "package_version": "1.2.0",
            "course_class_id": str(uuid.uuid4()),
        }
    )
    activity.teardown(event)
    assert activity.torn_down == [event]

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from conftest import context_dict

from evo_lms_activity_sdk import (
    ActivityContext,
    ContractError,
    Grade,
    LaunchState,
    Submission,
    SubmitResult,
    TeardownEvent,
)


def test_context_from_dict_parses_types():
    context = ActivityContext.from_dict(context_dict())
    assert isinstance(context.launch_session_id, uuid.UUID)
    assert context.activity.max_score == Decimal("10.00")
    assert context.attempt.deadline_at == datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc)
    assert context.learner.display_name == "Nguyễn Văn A"


def test_context_ignores_fields_added_later():
    data = context_dict(new_optional_field=True)
    data["activity"]["another"] = 1
    ActivityContext.from_dict(data)


def test_context_rejects_bad_uuid():
    with pytest.raises(ContractError) as caught:
        ActivityContext.from_dict(context_dict(launch_session_id="not-a-uuid"))
    assert caught.value.code == "invalid_request"


@pytest.mark.parametrize(
    "score, expected",
    [
        (8, "8.00"),
        ("8.5", "8.50"),
        (8.25, "8.25"),
        (Decimal("8.500"), "8.50"),
        (0, "0.00"),
        ("99999.99", "99999.99"),
    ],
)
def test_grade_accepts_contract_scores(score, expected):
    assert format(Grade(score=score).score, "f") == expected


@pytest.mark.parametrize(
    "score, code",
    [
        (-1, "score_out_of_range"),
        ("8.125", "invalid_request"),
        ("100000", "invalid_request"),
        ("NaN", "invalid_request"),
        (True, "invalid_request"),
        ("abc", "invalid_request"),
    ],
)
def test_grade_rejects_scores_outside_contract(score, code):
    with pytest.raises(ContractError) as caught:
        Grade(score=score)
    assert caught.value.code == code


def test_grade_feedback_limit():
    Grade(score=1, feedback="x" * 5000)
    with pytest.raises(ContractError):
        Grade(score=1, feedback="x" * 5001)


@pytest.mark.parametrize("progress", [-1, 101, 50.5, True])
def test_progress_limits(progress):
    with pytest.raises(ContractError):
        SubmitResult(progress=progress)
    with pytest.raises(ContractError):
        LaunchState(progress=progress)


def test_submission_needs_uuid_and_object_payload():
    with pytest.raises(ContractError):
        Submission(submission_id="x", payload={})
    with pytest.raises(ContractError):
        Submission(submission_id=uuid.uuid4(), payload=[1, 2])


def test_teardown_event_only_for_removing_events():
    with pytest.raises(ContractError):
        TeardownEvent(
            event_id=uuid.uuid4(),
            event_type="attempt.started",
            occurred_at="2026-12-03T06:00:00Z",
            type_key="flashcard",
            package_version="1.0.0",
        )


def test_types_are_frozen():
    grade = Grade(score=1)
    with pytest.raises(AttributeError):
        grade.score = Decimal(2)

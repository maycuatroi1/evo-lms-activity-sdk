"""The Python types follow contract v1 (contracts/activity-sdk.contract.json)."""

from __future__ import annotations

import dataclasses
import uuid

import evo_lms_activity_sdk as sdk
from evo_lms_activity_sdk import (
    ActivityContext,
    ActivityInfo,
    AttemptInfo,
    CourseClassInfo,
    Grade,
    LearnerInfo,
    TeardownEvent,
)


def _endpoint(contract, endpoint_id):
    return next(e for e in contract["endpoints"] if e["id"] == endpoint_id)


def _fields(cls):
    return {f.name for f in dataclasses.fields(cls)}


def test_contract_version(contract):
    assert sdk.CONTRACT_VERSION == contract["contract_version"]


def test_error_codes_match(contract):
    assert sdk.ERROR_CODES == contract["error_codes"]


def test_context_matches_activity_context_out(contract):
    response = _endpoint(contract, "activity_context")["response"]
    assert _fields(ActivityContext) == set(response["fields"])
    nested = response["nested"]
    assert _fields(ActivityInfo) == set(nested["activity"])
    assert _fields(LearnerInfo) == set(nested["learner"])
    assert _fields(CourseClassInfo) == set(nested["course_class"])
    assert _fields(AttemptInfo) == set(nested["attempt"])
    verify = _endpoint(contract, "launch_session_verify")["response"]
    assert set(verify["fields"]) == set(response["fields"])


def test_grade_matches_score_in(contract):
    request = _endpoint(contract, "activity_score")["request"]
    allowed = set(request["required"]) | set(request["optional"])
    # Grade carries only what the activity decides; the ids come from the SDK.
    assert _fields(Grade) == {"score", "feedback"}
    assert _fields(Grade) <= allowed
    ids = {
        "launch_session_id": uuid.uuid4(),
        "learner_id": uuid.uuid4(),
        "submission_id": uuid.uuid4(),
    }
    full = Grade(score="7.5", feedback="ok").to_score_in(**ids)
    assert set(full) == allowed
    assert not set(full) & set(request["forbidden"])
    bare = Grade(score=7).to_score_in(**ids)
    assert set(bare) == set(request["required"])
    assert bare["score"] == "7.00"


def test_teardown_event_matches_webhook(contract):
    webhook = contract["webhook"]
    allowed = set(webhook["fields"]["required"]) | set(webhook["fields"]["optional"])
    assert _fields(TeardownEvent) <= allowed
    assert set(webhook["fields"]["required"]) <= _fields(TeardownEvent)
    assert {"activity.deleted", "course_class.closed"} <= set(webhook["event_types"])

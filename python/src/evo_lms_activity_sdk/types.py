"""Data types passed to and returned by the hooks of ``AbstractActivity``.

Choice: standard-library frozen dataclasses with full type hints, checked in ``__post_init__``.
The package keeps zero runtime dependencies, so a school's service is free to pick its own web
framework and its own pydantic version.

The shapes follow contract v1 (contracts/activity-sdk.contract.json):

- ``ActivityContext`` is ``ActivityContextOut``, the answer of ``launch_session_verify`` and of
  ``activity_context``.
- ``Grade`` is the part of ``ScoreIn`` the activity decides (``score``, ``feedback``);
  ``Grade.to_score_in`` adds the ids the SDK knows and gives the body of ``activity_score``.
- ``TeardownEvent`` is a ``WebhookEventOut`` whose ``event_type`` removes the activity.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID

from .errors import ContractError

# A JSON Schema (Draft 2020-12) document, as a dict.
JsonSchema = dict[str, Any]

# ScoreIn.score: Decimal >= 0, at most 7 digits, 2 of them after the point.
SCORE_MAX_DIGITS = 7
SCORE_DECIMAL_PLACES = 2
SCORE_QUANTUM = Decimal(1).scaleb(-SCORE_DECIMAL_PLACES)
SCORE_MAX = Decimal(10) ** (SCORE_MAX_DIGITS - SCORE_DECIMAL_PLACES) - SCORE_QUANTUM
# ScoreIn.feedback: at most 5000 characters.
FEEDBACK_MAX_LENGTH = 5000
# ProgressIn.progress: integer 0 to 100.
PROGRESS_MIN = 0
PROGRESS_MAX = 100

TEARDOWN_EVENT_TYPES: tuple[str, ...] = ("activity.deleted", "course_class.closed")
TeardownEventType = Literal["activity.deleted", "course_class.closed"]


def _uuid(value: UUID | str, name: str) -> UUID:
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        raise ContractError("invalid_request", f"{name} must be a UUID, got {value!r}") from None


def _datetime(value: datetime | str | None, name: str) -> datetime | None:
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ContractError("invalid_request", f"{name} must be an ISO 8601 datetime") from None


def _decimal(value: Decimal | float | str, name: str) -> Decimal:
    if isinstance(value, bool):
        raise ContractError("invalid_request", f"{name} must be a number, got a bool")
    try:
        # str() first so a float such as 8.5 becomes Decimal("8.5"), not its binary expansion.
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ContractError("invalid_request", f"{name} must be a number, got {value!r}") from None
    if not number.is_finite():
        raise ContractError("invalid_request", f"{name} must be finite")
    return number


def _progress(value: int, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ContractError("invalid_request", f"{name} must be an int, got {value!r}")
    if not PROGRESS_MIN <= value <= PROGRESS_MAX:
        raise ContractError(
            "invalid_request", f"{name} must be between {PROGRESS_MIN} and {PROGRESS_MAX}"
        )
    return value


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ContractError("invalid_request", f"{name} must be an object")
    return dict(value)


# --- Context of a launch (ActivityContextOut) --------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ActivityInfo:
    """``ActivityContextOut.activity``: the activity as the LMS knows it."""

    id: UUID
    type_key: str
    package_version: str
    title: str
    # The config the teacher filled in, valid against ``config_schema``.
    config: dict[str, Any]
    is_graded: bool
    max_score: Decimal | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _uuid(self.id, "activity.id"))
        object.__setattr__(self, "config", _mapping(self.config, "activity.config"))
        if self.max_score is not None:
            object.__setattr__(self, "max_score", _decimal(self.max_score, "activity.max_score"))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ActivityInfo:
        return cls(
            id=data["id"],
            type_key=data["type_key"],
            package_version=data["package_version"],
            title=data["title"],
            config=data.get("config") or {},
            is_graded=bool(data["is_graded"]),
            max_score=data.get("max_score"),
        )


@dataclass(frozen=True, kw_only=True)
class LearnerInfo:
    """``ActivityContextOut.learner``. ``id`` is pseudonymous, stable per package and learner."""

    id: UUID
    display_name: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _uuid(self.id, "learner.id"))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LearnerInfo:
        return cls(id=data["id"], display_name=data["display_name"])


@dataclass(frozen=True, kw_only=True)
class CourseClassInfo:
    """``ActivityContextOut.course_class``."""

    id: UUID
    code: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "id", _uuid(self.id, "course_class.id"))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CourseClassInfo:
        return cls(id=data["id"], code=data["code"])


@dataclass(frozen=True, kw_only=True)
class AttemptInfo:
    """``ActivityContextOut.attempt``. ``remaining`` and ``deadline_at`` are None when unlimited."""

    index: int
    remaining: int | None = None
    deadline_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "deadline_at", _datetime(self.deadline_at, "attempt.deadline_at"))

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AttemptInfo:
        return cls(
            index=data["index"],
            remaining=data.get("remaining"),
            deadline_at=data.get("deadline_at"),
        )


@dataclass(frozen=True, kw_only=True)
class ActivityContext:
    """``ActivityContextOut``: who launches which activity, in which class, on which attempt.

    ``read_only`` is true when the package version is revoked: the learner sees the activity but
    cannot submit (UC CCACT-434, B2).
    """

    launch_session_id: UUID
    read_only: bool
    activity: ActivityInfo
    learner: LearnerInfo
    course_class: CourseClassInfo
    attempt: AttemptInfo

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "launch_session_id", _uuid(self.launch_session_id, "launch_session_id")
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ActivityContext:
        """Build from the JSON body of ``launch_session_verify`` or ``activity_context``.

        Fields the contract may add later (optional fields of v1) are ignored.
        """
        return cls(
            launch_session_id=data["launch_session_id"],
            read_only=bool(data["read_only"]),
            activity=ActivityInfo.from_dict(data["activity"]),
            learner=LearnerInfo.from_dict(data["learner"]),
            course_class=CourseClassInfo.from_dict(data["course_class"]),
            attempt=AttemptInfo.from_dict(data["attempt"]),
        )


# --- Hook inputs and results ------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class LaunchState:
    """Result of ``on_launch``: the starting state of one learner on one launch.

    ``state`` goes to the frontend bundle as is. ``progress`` is where the learner starts (0 for
    a new attempt, more when the service resumes earlier work).
    """

    state: dict[str, Any] = field(default_factory=dict)
    progress: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "state", _mapping(self.state, "LaunchState.state"))
        _progress(self.progress, "LaunchState.progress")


@dataclass(frozen=True, kw_only=True)
class Submission:
    """What a learner hands in.

    ``submission_id`` is chosen by the service (contract: ``ScoreIn.submission_id``) and is the
    idempotency key: the JS SDK re-sends a saved draft after an outage (UC CCACT-434, BR006), so
    ``on_submit`` and ``grade`` must give the same result for the same ``submission_id``.
    ``payload`` is valid against the manifest's ``payload_schema``.
    """

    submission_id: UUID
    payload: dict[str, Any]
    submitted_at: datetime | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "submission_id", _uuid(self.submission_id, "submission_id"))
        object.__setattr__(self, "payload", _mapping(self.payload, "Submission.payload"))
        object.__setattr__(self, "submitted_at", _datetime(self.submitted_at, "submitted_at"))


@dataclass(frozen=True, kw_only=True)
class SubmitResult:
    """Result of ``on_submit``.

    ``progress`` and ``completed`` become ``ProgressIn`` (progress 0 to 100). ``completed`` true
    asks the lifecycle to call ``grade`` when the activity is graded. ``state`` is the new state
    for the frontend bundle.
    """

    progress: int
    completed: bool = False
    state: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _progress(self.progress, "SubmitResult.progress")
        object.__setattr__(self, "state", _mapping(self.state, "SubmitResult.state"))


@dataclass(frozen=True, kw_only=True)
class Grade:
    """Result of ``grade``: the part of contract v1 ``ScoreIn`` the activity decides.

    ``score``: Decimal >= 0, at most 7 digits with 2 after the point (an int, a str or a float
    is converted). ``feedback``: at most 5000 characters. The check against the activity's
    ``max_score`` needs the context and runs in ``AbstractActivity``.
    """

    score: Decimal
    feedback: str | None = None

    def __post_init__(self) -> None:
        score = _decimal(self.score, "score")
        if score < 0:
            # ScoreIn.score is Field(ge=0): the LMS answers invalid_request, not score_out_of_range.
            raise ContractError("invalid_request", f"score must be >= 0, got {score}")
        if score > SCORE_MAX:
            raise ContractError(
                "invalid_request", f"score has more than {SCORE_MAX_DIGITS} digits: {score}"
            )
        quantized = score.quantize(SCORE_QUANTUM)
        if quantized != score:
            raise ContractError(
                "invalid_request",
                f"score has more than {SCORE_DECIMAL_PLACES} decimal places: {score}",
            )
        # Trailing zeros are harmless: 8.500 and 8.5 both become 8.50.
        object.__setattr__(self, "score", quantized)
        if self.feedback is not None:
            if not isinstance(self.feedback, str):
                raise ContractError("invalid_request", "feedback must be a str")
            if len(self.feedback) > FEEDBACK_MAX_LENGTH:
                raise ContractError(
                    "invalid_request",
                    f"feedback is longer than {FEEDBACK_MAX_LENGTH} characters",
                )

    def to_score_in(
        self,
        *,
        launch_session_id: UUID | str,
        learner_id: UUID | str,
        submission_id: UUID | str,
    ) -> dict[str, Any]:
        """Body of ``PUT /api/activity-sdk/v1/activities/{activity_id}/score`` (``ScoreIn``).

        ``score`` is a string so no float rounding happens on the way.
        """
        body: dict[str, Any] = {
            "launch_session_id": str(_uuid(launch_session_id, "launch_session_id")),
            "learner_id": str(_uuid(learner_id, "learner_id")),
            "submission_id": str(_uuid(submission_id, "submission_id")),
            "score": format(self.score, "f"),
        }
        if self.feedback is not None:
            body["feedback"] = self.feedback
        return body


@dataclass(frozen=True, kw_only=True)
class TeardownEvent:
    """Why ``on_teardown`` runs: a webhook that removes the activity (``WebhookEventOut``).

    ``activity.deleted`` carries ``activity_id``; ``course_class.closed`` carries
    ``course_class_id``. Scores already written stay in the LMS whatever the hook does.
    """

    event_id: UUID
    event_type: TeardownEventType
    occurred_at: datetime
    type_key: str
    package_version: str
    activity_id: UUID | None = None
    course_class_id: UUID | None = None

    def __post_init__(self) -> None:
        if self.event_type not in TEARDOWN_EVENT_TYPES:
            raise ContractError(
                "invalid_request",
                f"event_type {self.event_type!r} does not tear an activity down; "
                f"expected one of {', '.join(TEARDOWN_EVENT_TYPES)}",
            )
        object.__setattr__(self, "event_id", _uuid(self.event_id, "event_id"))
        object.__setattr__(self, "occurred_at", _datetime(self.occurred_at, "occurred_at"))
        if self.activity_id is not None:
            object.__setattr__(self, "activity_id", _uuid(self.activity_id, "activity_id"))
        if self.course_class_id is not None:
            object.__setattr__(
                self, "course_class_id", _uuid(self.course_class_id, "course_class_id")
            )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> TeardownEvent:
        return cls(
            event_id=data["event_id"],
            event_type=data["event_type"],
            occurred_at=data["occurred_at"],
            type_key=data["type_key"],
            package_version=data["package_version"],
            activity_id=data.get("activity_id"),
            course_class_id=data.get("course_class_id"),
        )


@dataclass(frozen=True, kw_only=True)
class SubmitOutcome:
    """What ``AbstractActivity.submit`` gives back: the hook's result and, when graded, the grade.

    ``grade`` is None when the submission is not complete or the activity is not graded.
    """

    result: SubmitResult
    grade: Grade | None = None

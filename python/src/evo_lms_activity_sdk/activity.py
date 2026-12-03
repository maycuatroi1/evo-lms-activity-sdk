"""``AbstractActivity``: the base class of a school's learning activity service.

A subclass overrides the hooks; the lifecycle methods (``describe_config``, ``launch``,
``submit``, ``teardown``) call them, check what they return and apply the rules of contract v1
before anything reaches the LMS.

Hooks, in lifecycle order:

- ``config_schema()``: the JSON Schema of the form a teacher fills in (required).
- ``on_launch(context)``: the starting state of one learner (required).
- ``on_submit(submission, context)``: take what the learner hands in (required).
- ``grade(submission, context)``: score and feedback (required when ``supports_score``).
- ``on_teardown(event)``: clean up when the activity is removed (optional, no-op by default).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, ClassVar

from .errors import (
    ContractError,
    HookResultError,
    MissingHookError,
    ReadOnlyLaunchError,
)
from .types import (
    ActivityContext,
    Grade,
    JsonSchema,
    LaunchState,
    Submission,
    SubmitOutcome,
    SubmitResult,
    TeardownEvent,
)

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

_REQUIRED_MARK = "__evo_required_hook__"


def _required_hook(func: Any) -> Any:
    setattr(func, _REQUIRED_MARK, True)
    return func


class AbstractActivity:
    """Base class of an activity service. Subclass it and override the hooks.

    ``supports_score`` mirrors the manifest field of the same name: when false, ``grade`` is not
    required and the LMS refuses scores (``type_not_scored``).
    """

    supports_score: ClassVar[bool] = True

    def __new__(cls, *args: Any, **kwargs: Any) -> AbstractActivity:
        missing = cls.missing_hooks()
        if missing:
            raise MissingHookError(cls, missing)
        return super().__new__(cls)

    @classmethod
    def required_hooks(cls) -> tuple[str, ...]:
        hooks = ("config_schema", "on_launch", "on_submit")
        return hooks + ("grade",) if cls.supports_score else hooks

    @classmethod
    def missing_hooks(cls) -> tuple[str, ...]:
        """Required hooks the class still inherits from ``AbstractActivity`` unchanged."""
        return tuple(
            name
            for name in cls.required_hooks()
            if getattr(getattr(cls, name, None), _REQUIRED_MARK, False)
        )

    # --- Hooks: override these ---------------------------------------------------------------

    @_required_hook
    def config_schema(self) -> JsonSchema:
        """JSON Schema (Draft 2020-12) of the config form a teacher fills in.

        It becomes ``config_schema`` of the manifest; the LMS hands the filled values back in
        ``ActivityContext.activity.config``.
        """
        raise NotImplementedError

    @_required_hook
    def on_launch(self, context: ActivityContext) -> LaunchState:
        """Build the starting state of ``context.learner`` for this launch.

        Runs once the launch ticket is verified. ``context.read_only`` true means the package
        version is revoked: show the learner's work, accept nothing.
        """
        raise NotImplementedError

    @_required_hook
    def on_submit(self, submission: Submission, context: ActivityContext) -> SubmitResult:
        """Take what the learner hands in and say how far they are.

        Must be idempotent by ``submission.submission_id``: a draft saved during an outage is
        sent again with the same id (UC CCACT-434, BR006).
        """
        raise NotImplementedError

    @_required_hook
    def grade(self, submission: Submission, context: ActivityContext) -> Grade:
        """Score a completed submission, with optional feedback.

        Called by ``submit`` when ``on_submit`` reports ``completed`` and the activity is graded.
        The score must not exceed ``context.activity.max_score``. Same ``submission_id``, same
        grade: the LMS answers ``idempotency_conflict`` to a different score for the same id.
        """
        raise NotImplementedError

    def on_teardown(self, event: TeardownEvent) -> None:
        """Clean up the service's own data when the activity is removed. Optional.

        Scores and progress already written stay in the LMS whatever this does.
        """
        return

    # --- Lifecycle: call these, do not override ----------------------------------------------

    def describe_config(self) -> JsonSchema:
        """Run ``config_schema`` and check it is a JSON Schema object of Draft 2020-12."""
        schema = self.config_schema()
        if not isinstance(schema, Mapping):
            raise HookResultError(type(self), "config_schema", "a dict (JSON Schema)", schema)
        dialect = schema.get("$schema", JSON_SCHEMA_DIALECT)
        if dialect != JSON_SCHEMA_DIALECT:
            raise ContractError(
                "invalid_manifest",
                f"config_schema must use JSON Schema Draft 2020-12 ($schema {JSON_SCHEMA_DIALECT})",
            )
        if schema.get("type", "object") != "object":
            raise ContractError("invalid_manifest", "config_schema must describe an object")
        return dict(schema)

    def launch(self, context: ActivityContext) -> LaunchState:
        """Run ``on_launch`` for a verified launch and check its result."""
        state = self.on_launch(context)
        if not isinstance(state, LaunchState):
            raise HookResultError(type(self), "on_launch", "LaunchState", state)
        return state

    def submit(self, submission: Submission, context: ActivityContext) -> SubmitOutcome:
        """Run ``on_submit``, then ``grade`` when the submission completes a graded activity.

        Raises ``ReadOnlyLaunchError`` on a read-only launch, ``ContractError`` with the code the
        LMS would answer when the grade breaks contract v1.
        """
        if context.read_only:
            raise ReadOnlyLaunchError(
                f"launch {context.launch_session_id} is read only: the package version is revoked"
            )
        # Checked before on_submit, so the service stores nothing the LMS will not score.
        if context.activity.is_graded and not self.supports_score:
            raise ContractError(
                "type_not_scored",
                f"{type(self).__qualname__} has supports_score = False but the activity is graded",
            )
        result = self.on_submit(submission, context)
        if not isinstance(result, SubmitResult):
            raise HookResultError(type(self), "on_submit", "SubmitResult", result)
        if not (result.completed and context.activity.is_graded):
            return SubmitOutcome(result=result)
        grade = self.grade(submission, context)
        if not isinstance(grade, Grade):
            raise HookResultError(type(self), "grade", "Grade", grade)
        max_score = context.activity.max_score
        if max_score is not None and grade.score > max_score:
            raise ContractError(
                "score_out_of_range", f"score {grade.score} is above max_score {max_score}"
            )
        return SubmitOutcome(result=result, grade=grade)

    def teardown(self, event: TeardownEvent) -> None:
        """Run ``on_teardown`` for a webhook that removes the activity."""
        self.on_teardown(event)

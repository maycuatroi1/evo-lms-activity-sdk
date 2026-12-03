"""EVO LMS Activity SDK, backend side.

Subclass ``AbstractActivity`` and override its hooks; see ``evo_lms_activity_sdk.activity``.
"""

from .activity import JSON_SCHEMA_DIALECT, AbstractActivity
from .errors import (
    ERROR_CODES,
    ActivitySdkError,
    ContractError,
    HookResultError,
    MissingHookError,
    ReadOnlyLaunchError,
)
from .types import (
    ActivityContext,
    ActivityInfo,
    AttemptInfo,
    CourseClassInfo,
    Grade,
    JsonSchema,
    LaunchState,
    LearnerInfo,
    Submission,
    SubmitOutcome,
    SubmitResult,
    TeardownEvent,
)

__version__ = "0.1.0"

# Version of contracts/activity-sdk.contract.json this package targets.
CONTRACT_VERSION = "1.0"

__all__ = [
    "CONTRACT_VERSION",
    "ERROR_CODES",
    "JSON_SCHEMA_DIALECT",
    "AbstractActivity",
    "ActivityContext",
    "ActivityInfo",
    "ActivitySdkError",
    "AttemptInfo",
    "ContractError",
    "CourseClassInfo",
    "Grade",
    "HookResultError",
    "JsonSchema",
    "LaunchState",
    "LearnerInfo",
    "MissingHookError",
    "ReadOnlyLaunchError",
    "Submission",
    "SubmitOutcome",
    "SubmitResult",
    "TeardownEvent",
]

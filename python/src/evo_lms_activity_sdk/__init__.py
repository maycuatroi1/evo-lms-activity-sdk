"""EVO LMS Activity SDK, backend side.

Subclass ``AbstractActivity`` and override its hooks; see ``evo_lms_activity_sdk.activity``.
Call the LMS with ``LmsClient``; see ``evo_lms_activity_sdk.client``. ``evo-activity serve``
(``evo_lms_activity_sdk.cli``) serves the class over HTTP with ``ActivityService``.
"""

from .activity import JSON_SCHEMA_DIALECT, AbstractActivity
from .client import LmsApiError, LmsClient, ProgressRecord, ScoreRecord
from .errors import (
    ERROR_CODES,
    ActivitySdkError,
    ContractError,
    HookResultError,
    MissingHookError,
    ReadOnlyLaunchError,
)
from .manifest import ManifestError, load_manifest, validate_manifest
from .service import ActivityService, make_server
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
    "ActivityService",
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
    "LmsApiError",
    "LmsClient",
    "ManifestError",
    "MissingHookError",
    "ProgressRecord",
    "ReadOnlyLaunchError",
    "ScoreRecord",
    "Submission",
    "SubmitOutcome",
    "SubmitResult",
    "TeardownEvent",
    "load_manifest",
    "make_server",
    "validate_manifest",
]

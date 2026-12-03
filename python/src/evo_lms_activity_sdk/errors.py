"""Errors raised by the SDK.

``ERROR_CODES`` mirrors ``error_codes`` of contracts/activity-sdk.contract.json (contract v1): the
code an LMS answer carries and the HTTP status that goes with it. A test keeps the two equal.
"""

from __future__ import annotations

from collections.abc import Iterable

ERROR_CODES: dict[str, int] = {
    "invalid_request": 400,
    "invalid_manifest": 422,
    "type_key_invalid": 422,
    "type_key_reserved": 422,
    "invalid_credential": 401,
    "service_suspended": 403,
    "scope_forbidden": 403,
    "launch_token_not_found": 404,
    "launch_token_expired": 410,
    "launch_token_consumed": 409,
    "activity_not_in_tenant": 404,
    "learner_not_in_session": 404,
    "package_version_revoked": 409,
    "activity_locked": 403,
    "type_not_scored": 422,
    "score_out_of_range": 422,
    "idempotency_conflict": 409,
    "upstream_unavailable": 502,
    "internal_error": 500,
    # Package and credential admin of Company Console (step 41).
    "self_approve_forbidden": 403,
    "reason_required": 422,
    "version_not_submitted": 409,
    "credential_not_found": 404,
    "credential_revoked": 409,
    "tenant_not_bound": 409,
    "invalid_scope": 422,
    # Activity packages of a school, managed by its System Admin from the LMS (step 42).
    "permission_denied": 403,
    "upload_not_found": 404,
    "version_not_draft": 409,
    "review_pending": 409,
    "version_not_approved": 409,
    "no_previous_version": 409,
    # Extension activities of a class, created by its instructors from the LMS (step 44).
    "invalid_config": 422,
    "package_not_available": 409,
    "class_ended": 409,
}


class ActivitySdkError(Exception):
    """Base class of every error the SDK raises."""


class ContractError(ActivitySdkError):
    """A rule of contract v1 is broken; ``code`` is one of ``ERROR_CODES``.

    The SDK raises it before the LMS would, so the service learns the same code without a call.
    """

    def __init__(self, code: str, detail: str) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown contract error code: {code!r}")
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.status = ERROR_CODES[code]


class MissingHookError(ActivitySdkError, TypeError):
    """An ``AbstractActivity`` subclass does not override a hook it must provide."""

    def __init__(self, cls: type, hooks: Iterable[str]) -> None:
        self.activity_class = cls
        self.hooks = tuple(hooks)
        names = ", ".join(self.hooks)
        super().__init__(
            f"{cls.__qualname__} does not implement the required hook(s): {names}. "
            "Override each one in the subclass (see AbstractActivity for the signatures)."
        )


class HookResultError(ActivitySdkError, TypeError):
    """A hook returned a value of the wrong type."""

    def __init__(self, cls: type, hook: str, expected: str, got: object) -> None:
        self.activity_class = cls
        self.hook = hook
        super().__init__(
            f"{cls.__qualname__}.{hook} must return {expected}, got {type(got).__name__}"
        )


class ReadOnlyLaunchError(ActivitySdkError):
    """The launch is read only (package version revoked): the learner cannot submit."""

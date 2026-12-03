"""``LmsClient``: the school's service calls the LMS through contract v1.

It wraps the SDK surface under ``/api/activity-sdk/v1``:

- ``POST /token``: client credentials (RFC 6749 section 4.4) for a short-lived access token. The
  client fetches it on the first call and again shortly before it expires, or once when the LMS
  answers ``invalid_credential`` (the secret was rotated, the token ended early).
- ``POST /launch-sessions/verify`` (``verify_launch``): trade the launch ticket once.
- ``GET /activities/{activity_id}/context`` (``get_context``).
- ``PUT /activities/{activity_id}/progress`` (``put_progress``).
- ``PUT /activities/{activity_id}/score`` (``put_score``).

A failed call raises ``LmsApiError`` carrying the contract's stable ``code``. Connection errors and
the answers 429, 502, 503 and 504 are retried with exponential backoff; ``verify_launch`` is not
retried once the request may have reached the LMS, since a ticket is single use. Redirects are
not followed, so the credentials never go to another host; a 3xx raises ``internal_error``.

Standard library only (``urllib``), like the rest of the package. The client secret and the access
token never reach a log line, an exception message or ``repr``.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from .errors import ActivitySdkError
from .types import ActivityContext, Grade, _datetime, _decimal, _progress, _uuid

logger = logging.getLogger(__name__)

API_PREFIX = "/api/activity-sdk/v1"
TOKEN_PATH = "/token"
GRANT_TYPE = "client_credentials"

# Environment variables read by ``LmsClient.from_env``.
ENV_BASE_URL = "EVO_LMS_BASE_URL"
ENV_CLIENT_ID = "EVO_LMS_CLIENT_ID"
ENV_CLIENT_SECRET = "EVO_LMS_CLIENT_SECRET"
ENV_SCOPE = "EVO_LMS_SCOPE"
ENV_TIMEOUT = "EVO_LMS_TIMEOUT_SECONDS"
ENV_MAX_RETRIES = "EVO_LMS_MAX_RETRIES"

DEFAULT_TIMEOUT = 10.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_BACKOFF = 0.5
MAX_BACKOFF = 8.0
# Fetch a new token this many seconds before the current one expires.
TOKEN_LEEWAY_SECONDS = 30

RETRY_STATUSES = frozenset({429, 502, 503, 504})


class LmsApiError(ActivitySdkError):
    """The LMS refused a call, or could not be reached.

    ``code`` is the stable code of the answer (``ActivitySdkErrorOut.code``), one of
    ``ERROR_CODES`` for contract v1; branch on it, not on ``status`` or ``detail``. A code added
    to v1 later comes through as is. An answer without a contract body gets ``upstream_unavailable``
    (unreachable, 502, 503, 504) or ``internal_error`` (anything else). ``status`` is None when
    no answer came.
    """

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        status: int | None = None,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(f"{code}: {detail}" if status is None else f"{code} ({status}): {detail}")
        self.code = code
        self.detail = detail
        self.status = status
        self.errors = errors


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: bytes
    headers: Mapping[str, str] = field(default_factory=dict)


# (method, url, headers, body, timeout) -> HttpResponse; raises OSError when nothing came back.
Transport = Callable[[str, str, Mapping[str, str], bytes | None, float], HttpResponse]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib would carry the Authorization header (client secret or
    access token) to whatever host the Location names. A 3xx comes back as an answer instead."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def urllib_transport(
    method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
) -> HttpResponse:
    request = urllib.request.Request(url, data=body, method=method, headers=dict(headers))
    try:
        with _opener.open(request, timeout=timeout) as response:
            return HttpResponse(response.status, response.read(), dict(response.headers))
    except urllib.error.HTTPError as exc:
        with exc:
            return HttpResponse(exc.code, exc.read(), dict(exc.headers or {}))


@dataclass(frozen=True, kw_only=True)
class ProgressRecord:
    """``ProgressOut``: the progress the LMS recorded."""

    activity_id: UUID
    learner_id: UUID
    progress: int
    completed: bool
    recorded_at: datetime

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ProgressRecord:
        return cls(
            activity_id=_uuid(data["activity_id"], "activity_id"),
            learner_id=_uuid(data["learner_id"], "learner_id"),
            progress=int(data["progress"]),
            completed=bool(data["completed"]),
            recorded_at=_datetime(data["recorded_at"], "recorded_at"),  # type: ignore[arg-type]
        )


@dataclass(frozen=True, kw_only=True)
class ScoreRecord:
    """``ScoreOut``: the score the LMS recorded; ``replayed`` when ``submission_id`` was seen."""

    activity_id: UUID
    learner_id: UUID
    submission_id: UUID
    score: Decimal
    max_score: Decimal
    recorded_at: datetime
    replayed: bool

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScoreRecord:
        return cls(
            activity_id=_uuid(data["activity_id"], "activity_id"),
            learner_id=_uuid(data["learner_id"], "learner_id"),
            submission_id=_uuid(data["submission_id"], "submission_id"),
            score=_decimal(data["score"], "score"),
            max_score=_decimal(data["max_score"], "max_score"),
            recorded_at=_datetime(data["recorded_at"], "recorded_at"),  # type: ignore[arg-type]
            replayed=bool(data["replayed"]),
        )


class LmsClient:
    """Client of the LMS for one service credential.

    Build it with ``LmsClient.from_env()`` or pass the values. ``base_url`` is the LMS origin,
    such as ``https://lms.example.com``; the client adds ``/api/activity-sdk/v1``. Safe to share
    between threads.
    """

    def __init__(
        self,
        base_url: str,
        client_id: str,
        client_secret: str,
        *,
        scope: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        backoff: float = DEFAULT_BACKOFF,
        transport: Transport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not base_url:
            raise ValueError("base_url is required")
        if not client_id or not client_secret:
            raise ValueError("client_id and client_secret are required")
        parsed = urllib.parse.urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("base_url must be an absolute http(s) URL")
        if parsed.username or parsed.password:
            raise ValueError("base_url must not carry user:password@")
        if max_retries < 0:
            raise ValueError("max_retries must be >= 0")
        self.base_url = base_url.rstrip("/")
        self.client_id = client_id
        self.__secret = client_secret
        self.scope = scope or None
        self.timeout = timeout
        self.max_retries = max_retries
        self.backoff = backoff
        self._transport = transport or urllib_transport
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self.__token: str | None = None
        self._token_expires_at = 0.0

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, **kwargs: Any) -> LmsClient:
        """Read ``EVO_LMS_BASE_URL``, ``EVO_LMS_CLIENT_ID``, ``EVO_LMS_CLIENT_SECRET`` and the
        optional ``EVO_LMS_SCOPE``, ``EVO_LMS_TIMEOUT_SECONDS``, ``EVO_LMS_MAX_RETRIES``.

        A missing variable is named in the error; its value never is.
        """
        env = os.environ if environ is None else environ
        missing = [n for n in (ENV_BASE_URL, ENV_CLIENT_ID, ENV_CLIENT_SECRET) if not env.get(n)]
        if missing:
            raise ValueError(f"missing environment variable(s): {', '.join(missing)}")
        options: dict[str, Any] = {"scope": env.get(ENV_SCOPE) or None}
        if env.get(ENV_TIMEOUT):
            options["timeout"] = _env_number(env, ENV_TIMEOUT, float)
        if env.get(ENV_MAX_RETRIES):
            options["max_retries"] = _env_number(env, ENV_MAX_RETRIES, int)
        options.update(kwargs)
        return cls(env[ENV_BASE_URL], env[ENV_CLIENT_ID], env[ENV_CLIENT_SECRET], **options)

    def __repr__(self) -> str:
        return f"{type(self).__name__}(base_url={self.base_url!r}, client_id={self.client_id!r})"

    # --- Endpoints ----------------------------------------------------------------------------

    def verify_launch(self, launch_token: str) -> ActivityContext:
        """``launch_session_verify``: trade the ticket the frontend bundle passed on, once.

        Not retried after the request may have reached the LMS: a second try would only answer
        ``launch_token_consumed``.
        """
        return ActivityContext.from_dict(self.verify_launch_data(launch_token))

    def verify_launch_data(self, launch_token: str) -> dict[str, Any]:
        """``verify_launch`` giving the JSON body as the LMS sent it (``ActivityContextOut``),
        with the optional fields ``ActivityContext`` leaves out. ``evo-activity serve`` passes
        it on to the frontend bundle unchanged.
        """
        if not isinstance(launch_token, str) or not launch_token:
            raise ValueError("launch_token is required")
        return self._call(
            "POST", "/launch-sessions/verify", body={"launch_token": launch_token}, idempotent=False
        )

    def get_context(self, activity_id: UUID | str, launch_session_id: UUID | str) -> ActivityContext:
        """``activity_context``: the context of a launch session already verified."""
        activity = _uuid(activity_id, "activity_id")
        session = _uuid(launch_session_id, "launch_session_id")
        data = self._call(
            "GET",
            f"/activities/{activity}/context",
            query={"launch_session_id": str(session)},
        )
        return ActivityContext.from_dict(data)

    def put_progress(
        self,
        activity_id: UUID | str,
        *,
        launch_session_id: UUID | str,
        learner_id: UUID | str,
        progress: int,
        completed: bool = False,
    ) -> ProgressRecord:
        """``activity_progress``: progress 0 to 100 of the learner of the session."""
        activity = _uuid(activity_id, "activity_id")
        body = {
            "launch_session_id": str(_uuid(launch_session_id, "launch_session_id")),
            "learner_id": str(_uuid(learner_id, "learner_id")),
            "progress": _progress(progress, "progress"),
            "completed": bool(completed),
        }
        data = self._call("PUT", f"/activities/{activity}/progress", body=body)
        return ProgressRecord.from_dict(data)

    def put_score(
        self,
        activity_id: UUID | str,
        grade: Grade,
        *,
        launch_session_id: UUID | str,
        learner_id: UUID | str,
        submission_id: UUID | str,
    ) -> ScoreRecord:
        """``activity_score``: write ``grade``. Safe to retry: ``submission_id`` is the
        idempotency key, so the same payload gives back the first result with ``replayed``.
        """
        if not isinstance(grade, Grade):
            raise TypeError(f"grade must be a Grade, got {type(grade).__name__}")
        activity = _uuid(activity_id, "activity_id")
        body = grade.to_score_in(
            launch_session_id=launch_session_id,
            learner_id=learner_id,
            submission_id=submission_id,
        )
        data = self._call("PUT", f"/activities/{activity}/score", body=body)
        return ScoreRecord.from_dict(data)

    # --- Token --------------------------------------------------------------------------------

    def _access_token(self, *, force: bool = False) -> str:
        with self._lock:
            if not force and self.__token and self._clock() < self._token_expires_at:
                return self.__token
            form: dict[str, str] = {"grant_type": GRANT_TYPE}
            if self.scope:
                form["scope"] = self.scope
            basic = base64.b64encode(f"{self.client_id}:{self.__secret}".encode()).decode("ascii")
            started = self._clock()
            data = self._send(
                "POST",
                TOKEN_PATH,
                headers={
                    "Authorization": f"Basic {basic}",
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                body=urllib.parse.urlencode(form).encode("ascii"),
                idempotent=True,
            )
            token = data.get("access_token")
            if not isinstance(token, str) or not token:
                raise LmsApiError("internal_error", "token answer carries no access_token")
            try:
                expires_in = int(data.get("expires_in", 0))
            except (TypeError, ValueError):
                expires_in = 0
            self.__token = token
            self._token_expires_at = started + max(expires_in - TOKEN_LEEWAY_SECONDS, 0)
            logger.debug("Activity SDK access token issued, expires in %ss", expires_in)
            return token

    # --- Transport ----------------------------------------------------------------------------

    def _call(
        self,
        method: str,
        path: str,
        *,
        query: Mapping[str, str] | None = None,
        body: Mapping[str, Any] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        raw = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        if query:
            path = f"{path}?{urllib.parse.urlencode(query)}"
        refreshed = False
        while True:
            token = self._access_token(force=refreshed)
            headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
            if raw is not None:
                headers["Content-Type"] = "application/json"
            try:
                return self._send(method, path, headers=headers, body=raw, idempotent=idempotent)
            except LmsApiError as exc:
                # A rotated secret or a token ended early: one fresh token, then give up.
                if exc.code == "invalid_credential" and not refreshed:
                    logger.info("Activity SDK token refused, fetching a new one")
                    refreshed = True
                    continue
                raise

    def _send(
        self,
        method: str,
        path: str,
        *,
        headers: Mapping[str, str],
        body: bytes | None,
        idempotent: bool,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{API_PREFIX}{path}"
        attempt = 0
        while True:
            try:
                response = self._transport(method, url, headers, body, self.timeout)
            except OSError as exc:  # includes timeouts
                # The request may have reached the LMS: retry only what is safe to repeat.
                error = LmsApiError("upstream_unavailable", f"LMS unreachable: {type(exc).__name__}")
                if not idempotent or attempt >= self.max_retries:
                    raise error from None
                delay = self._delay(attempt, None)
                logger.warning(
                    "Activity SDK %s %s unreachable, retry %d in %.2fs",
                    method, _log_path(path), attempt + 1, delay,
                )
            else:
                if 200 <= response.status < 300:
                    return _json_object(response)
                error = _error_from(response)
                if (
                    response.status not in RETRY_STATUSES
                    or not idempotent
                    or attempt >= self.max_retries
                ):
                    raise error
                delay = self._delay(attempt, response.headers)
                logger.warning(
                    "Activity SDK %s %s answered %d %s, retry %d in %.2fs",
                    method, _log_path(path), response.status, error.code, attempt + 1, delay,
                )
            self._sleep(delay)
            attempt += 1

    def _delay(self, attempt: int, headers: Mapping[str, str] | None) -> float:
        retry_after = _retry_after(headers)
        if retry_after is not None:
            return min(retry_after, MAX_BACKOFF)
        base = min(self.backoff * (2**attempt), MAX_BACKOFF)
        # Full jitter on the upper half so retries of many services do not land together.
        return base / 2 + random.uniform(0, base / 2)


def _env_number(env: Mapping[str, str], name: str, kind: type) -> Any:
    try:
        return kind(env[name])
    except ValueError:
        raise ValueError(f"environment variable {name} must be a {kind.__name__}") from None


def _log_path(path: str) -> str:
    # The query carries ids only, but keep log lines to the route.
    return path.split("?", 1)[0]


def _retry_after(headers: Mapping[str, str] | None) -> float | None:
    if not headers:
        return None
    for name, value in headers.items():
        if name.lower() == "retry-after":
            try:
                return max(float(value), 0.0)
            except (TypeError, ValueError):
                return None
    return None


def _json_object(response: HttpResponse) -> dict[str, Any]:
    try:
        data = json.loads(response.body or b"null")
    except ValueError:
        raise LmsApiError(
            "internal_error", "LMS answer is not JSON", status=response.status
        ) from None
    if not isinstance(data, dict):
        raise LmsApiError("internal_error", "LMS answer is not a JSON object", status=response.status)
    return data


def _error_from(response: HttpResponse) -> LmsApiError:
    """``ActivitySdkErrorOut`` {code, detail, errors?} into ``LmsApiError``."""
    try:
        data = json.loads(response.body or b"null")
    except ValueError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("code"), str) and data["code"]:
        errors = data.get("errors")
        return LmsApiError(
            data["code"],
            str(data.get("detail") or ""),
            status=response.status,
            errors=errors if isinstance(errors, list) else None,
        )
    code = "upstream_unavailable" if response.status in (502, 503, 504) else "internal_error"
    return LmsApiError(code, f"LMS answered HTTP {response.status}", status=response.status)

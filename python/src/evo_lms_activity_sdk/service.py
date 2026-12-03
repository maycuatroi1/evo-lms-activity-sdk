"""The HTTP service ``evo-activity serve`` runs: the routes the frontend bundle calls.

Routes (js/PROTOCOL.md, "Routes of the school's service"):

- ``POST /launch`` ``{launch_token}``: verify the ticket at the LMS once, run ``on_launch``, and
  answer ``{session_token, context, state, progress}``. ``session_token`` is an opaque token this
  service issues; the bundle sends it as ``Authorization: Bearer`` on the next calls.
- ``PUT /state`` ``{state, progress?}``: keep the learner's working state for the session.
- ``POST /submit`` ``{submission_id, payload, submitted_at?}``: run ``on_submit`` and ``grade``
  through ``AbstractActivity.submit``, write progress and score to the LMS, answer
  ``SubmitResult`` ``{progress, completed, state}`` plus ``score`` and ``feedback`` when graded.
- ``GET /healthz``: liveness, for a container health check.

Errors answer ``ActivitySdkErrorOut`` ``{code, detail, errors}`` with a code of contract v1.
Sessions live in this process's memory: run one process per activity, or put sticky sessions in
front. The launch ticket, the session token and the LMS credential never reach a log line.

Standard library only (``http.server``), like the rest of the package; for heavy traffic, mount
``ActivityService.handle`` in the web framework of your choice.
"""

from __future__ import annotations

import hashlib
import json
import logging
import secrets
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from .activity import AbstractActivity
from .client import LmsApiError, LmsClient
from .errors import ERROR_CODES, ActivitySdkError, ContractError, ReadOnlyLaunchError
from .types import ActivityContext, Submission, _progress

logger = logging.getLogger(__name__)

DEFAULT_SESSION_TTL_SECONDS = 4 * 3600
MAX_BODY_BYTES = 1024 * 1024
# Seconds a connection may stay silent before the server drops it.
REQUEST_TIMEOUT_SECONDS = 30
# Submissions of different keys run in parallel; the same key waits on one of these.
SUBMIT_LOCK_STRIPES = 64
SESSION_TOKEN_BYTES = 32

# LMS answers that mean the package turned read only: the session stops writing.
READ_ONLY_CODES = frozenset({"package_version_revoked", "service_suspended"})
# LMS answers about this service's own credential: the bundle can do nothing about them.
SERVICE_CREDENTIAL_CODES = frozenset({"invalid_credential", "scope_forbidden"})

Answer = tuple[int, dict[str, Any], dict[str, str]]


@dataclass
class _Session:
    context: ActivityContext
    expires_at: float
    read_only: bool
    state: dict[str, Any]
    progress: int
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class _Answered:
    # The body the bundle sent and the answer it got, kept for a resend.
    body: dict[str, Any]
    answer: dict[str, Any]
    expires_at: float


# (activity_id, learner_id, submission_id): the same learner may resend from a new launch.
_SubmissionKey = tuple[str, str, str]


class _Refusal(Exception):
    def __init__(self, code: str, detail: str, status: int | None = None) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.status = status or ERROR_CODES[code]


class ActivityService:
    """Serves one ``AbstractActivity`` to the frontend bundle, framework free.

    ``handle(method, path, headers, body)`` gives ``(status, json_body, headers)``;
    ``make_server`` puts it behind ``http.server``. ``cors_origins`` are the origins the bundle
    runs on (``*`` for any): the bundle calls without cookies and with a bearer token, so no
    ``Access-Control-Allow-Credentials`` is sent.
    """

    def __init__(
        self,
        activity: AbstractActivity,
        lms: LmsClient,
        manifest: Mapping[str, Any],
        *,
        cors_origins: Iterable[str] = (),
        session_ttl: float = DEFAULT_SESSION_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.activity = activity
        self.lms = lms
        self.manifest = dict(manifest)
        self.cors_origins = frozenset(o.rstrip("/") for o in cors_origins if o)
        self.session_ttl = session_ttl
        self._clock = clock
        self._sessions: dict[str, _Session] = {}
        self._answered: dict[_SubmissionKey, _Answered] = {}
        self._submit_locks = tuple(threading.Lock() for _ in range(SUBMIT_LOCK_STRIPES))
        self._lock = threading.Lock()

    # --- Entry point --------------------------------------------------------------------------

    def handle(
        self, method: str, path: str, headers: Mapping[str, str], body: bytes
    ) -> Answer:
        headers = {k.lower(): v for k, v in headers.items()}
        path = path.split("?", 1)[0].rstrip("/") or "/"
        cors = self._cors_headers(headers.get("origin"))
        routes: dict[str, dict[str, Callable[[dict[str, str], bytes], dict[str, Any]]]] = {
            "/launch": {"POST": self._launch},
            "/state": {"PUT": self._state},
            "/submit": {"POST": self._submit},
            "/healthz": {"GET": self._health},
        }
        route = routes.get(path)
        if route is None:
            return _error(404, "invalid_request", f"no route {path}", cors)
        if method == "OPTIONS":
            allowed = ", ".join([*route, "OPTIONS"])
            return 204, {}, {**cors, "Access-Control-Allow-Methods": allowed} if cors else {}
        handler = route.get(method)
        if handler is None:
            return _error(405, "invalid_request", f"{method} is not allowed on {path}", cors)
        try:
            return 200, handler(headers, body), cors
        except _Refusal as refusal:
            return _error(refusal.status, refusal.code, refusal.detail, cors)
        except Exception:  # noqa: BLE001 - one bad request must not stop the service
            logger.exception("evo-activity %s %s failed", method, path)
            return _error(500, "internal_error", "the activity service failed", cors)

    # --- Routes -------------------------------------------------------------------------------

    def _health(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        return {
            "status": "ok",
            "type_key": self.manifest.get("type_key"),
            "version": self.manifest.get("version"),
        }

    def _launch(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        data = _json_body(body, required={"launch_token"})
        token = data["launch_token"]
        if not isinstance(token, str) or not token:
            raise _Refusal("invalid_request", "launch_token must be a non-empty string")
        raw = self._lms(lambda: self.lms.verify_launch_data(token))
        try:
            context = ActivityContext.from_dict(raw)
        except (KeyError, TypeError, ContractError):
            logger.error("evo-activity: the LMS answered verify without a valid ActivityContextOut")
            raise _Refusal("internal_error", "the LMS answer has no valid context") from None
        launched = self._hook(lambda: self.activity.launch(context))
        session_token = secrets.token_urlsafe(SESSION_TOKEN_BYTES)
        session = _Session(
            context=context,
            expires_at=self._clock() + self.session_ttl,
            read_only=context.read_only,
            state=dict(launched.state),
            progress=launched.progress,
        )
        with self._lock:
            self._prune()
            self._sessions[_digest(session_token)] = session
        logger.info(
            "evo-activity launch session %s of activity %s", context.launch_session_id, context.activity.id
        )
        return {
            "session_token": session_token,
            "context": raw,
            "state": launched.state,
            "progress": launched.progress,
        }

    def _state(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        session = self._session(headers)
        data = _json_body(body, required={"state"}, optional={"progress"})
        state = data["state"]
        if not isinstance(state, dict):
            raise _Refusal("invalid_request", "state must be a JSON object")
        progress = data.get("progress")
        if progress is not None:
            progress = self._hook(lambda: _progress(progress, "progress"))
        with session.lock:
            _writable(session)
            session.state = state
            if progress is not None:
                session.progress = progress
            # Progress that counts reaches the LMS from /submit; this one is the bundle's own.
            return {"saved": True, "progress": session.progress}

    def _submit(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        session = self._session(headers)
        data = _json_body(body, required={"submission_id", "payload"}, optional={"submitted_at"})
        submission = self._hook(
            lambda: Submission(
                submission_id=data["submission_id"],
                payload=data["payload"],
                submitted_at=data.get("submitted_at"),
            )
        )
        context = session.context
        key = (str(context.activity.id), str(context.learner.id), str(submission.submission_id))
        # The JS SDK resends a draft with the same submission_id, also from the next launch
        # (js/PROTOCOL.md): one submission of a key at a time, and a resend gets the first answer.
        with self._submit_locks[hash(key) % SUBMIT_LOCK_STRIPES], session.lock:
            with self._lock:
                seen = self._answered.get(key)
                if seen is not None and seen.expires_at <= self._clock():
                    del self._answered[key]
                    seen = None
            if seen is not None:
                if seen.body != data:
                    raise _Refusal(
                        "idempotency_conflict", "submission_id was already used with another body"
                    )
                return seen.answer
            _writable(session)
            outcome = self._hook(lambda: self.activity.submit(submission, context))
            result = outcome.result
            ids = {
                "launch_session_id": context.launch_session_id,
                "learner_id": context.learner.id,
            }
            self._lms(
                lambda: self.lms.put_progress(
                    context.activity.id, **ids, progress=result.progress, completed=result.completed
                ),
                session,
            )
            answer: dict[str, Any] = {
                "progress": result.progress,
                "completed": result.completed,
                "state": result.state,
            }
            if outcome.grade is not None:
                grade = outcome.grade
                self._lms(
                    lambda: self.lms.put_score(
                        context.activity.id, grade, **ids, submission_id=submission.submission_id
                    ),
                    session,
                )
                answer["score"] = format(grade.score, "f")
                if grade.feedback is not None:
                    answer["feedback"] = grade.feedback
            session.progress = result.progress
            if result.state:
                session.state = dict(result.state)
            with self._lock:
                self._answered[key] = _Answered(data, answer, self._clock() + self.session_ttl)
            return answer

    # --- Helpers ------------------------------------------------------------------------------

    def _session(self, headers: dict[str, str]) -> _Session:
        auth = headers.get("authorization", "")
        scheme, _, token = auth.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise _Refusal("invalid_credential", "Authorization: Bearer <session_token> is required")
        with self._lock:
            session = self._sessions.get(_digest(token.strip()))
            if session is not None and session.expires_at <= self._clock():
                del self._sessions[_digest(token.strip())]
                session = None
        if session is None:
            raise _Refusal("invalid_credential", "unknown or expired session; launch again")
        return session

    def _prune(self) -> None:
        now = self._clock()
        for key in [k for k, s in self._sessions.items() if s.expires_at <= now]:
            del self._sessions[key]
        for answered in [k for k, a in self._answered.items() if a.expires_at <= now]:
            del self._answered[answered]

    def _hook(self, call: Callable[[], Any]) -> Any:
        """Run activity code; a broken contract rule answers its own code."""
        try:
            return call()
        except ReadOnlyLaunchError as exc:
            raise _Refusal("package_version_revoked", str(exc)) from None
        except ContractError as exc:
            raise _Refusal(exc.code, exc.detail) from None

    def _lms(self, call: Callable[[], Any], session: _Session | None = None) -> Any:
        """Call the LMS; pass its contract code on to the bundle."""
        try:
            return call()
        except LmsApiError as exc:
            if session is not None and exc.code in READ_ONLY_CODES:
                session.read_only = True
            if exc.code in SERVICE_CREDENTIAL_CODES:
                logger.error("evo-activity: the LMS refused this service's credential (%s)", exc.code)
                raise _Refusal("internal_error", "the activity service cannot reach the LMS") from None
            status = ERROR_CODES.get(exc.code)
            if status is None:
                raise _Refusal("upstream_unavailable", "the LMS answered an unknown error") from None
            raise _Refusal(exc.code, exc.detail, status) from None
        except ActivitySdkError as exc:
            if isinstance(exc, ContractError):
                raise _Refusal(exc.code, exc.detail) from None
            raise

    def _cors_headers(self, origin: str | None) -> dict[str, str]:
        if not origin or not self.cors_origins:
            return {}
        if "*" in self.cors_origins:
            return {**_CORS_BASE, "Access-Control-Allow-Origin": "*"}
        if origin.rstrip("/") in self.cors_origins:
            return {**_CORS_BASE, "Access-Control-Allow-Origin": origin, "Vary": "Origin"}
        return {"Vary": "Origin"}


_CORS_BASE = {
    "Access-Control-Allow-Headers": "authorization, content-type",
    "Access-Control-Max-Age": "600",
}


def _digest(token: str) -> str:
    # Sessions are keyed by a hash, so the token itself is never held or compared.
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _writable(session: _Session) -> None:
    if session.read_only:
        raise _Refusal("package_version_revoked", "the launch is read only")


def _json_body(
    body: bytes, *, required: set[str], optional: Iterable[str] = ()
) -> dict[str, Any]:
    try:
        data = json.loads(body or b"null")
    except ValueError:
        raise _Refusal("invalid_request", "the body is not JSON") from None
    if not isinstance(data, dict):
        raise _Refusal("invalid_request", "the body must be a JSON object")
    missing = sorted(required - set(data))
    if missing:
        raise _Refusal("invalid_request", f"missing field(s): {', '.join(missing)}")
    unknown = sorted(set(data) - required - set(optional))
    if unknown:
        raise _Refusal("invalid_request", f"unknown field(s): {', '.join(unknown)}")
    return data


def _error(status: int, code: str, detail: str, headers: dict[str, str]) -> Answer:
    return status, {"code": code, "detail": detail, "errors": None}, headers


def _content_length(value: str | None) -> int | None:
    """The body length, 0 when absent, None when the header is not a non-negative integer."""
    if value is None or value.strip() == "":
        return 0
    value = value.strip()
    return int(value) if value.isascii() and value.isdigit() else None


def make_server(service: ActivityService, host: str, port: int) -> ThreadingHTTPServer:
    """An ``http.server`` that answers with ``service``; call ``serve_forever`` on it."""

    class Handler(BaseHTTPRequestHandler):
        server_version = "evo-activity"
        sys_version = ""
        # A client that stops sending does not hold a thread for ever.
        timeout = REQUEST_TIMEOUT_SECONDS

        def _any(self) -> None:
            started = time.monotonic()
            length = _content_length(self.headers.get("Content-Length"))
            if length is None:
                status, payload, extra = _error(
                    400, "invalid_request", "Content-Length must be an integer >= 0", {}
                )
                self.close_connection = True
            elif length > MAX_BODY_BYTES:
                status, payload, extra = _error(413, "invalid_request", "the body is too large", {})
                self.close_connection = True
            else:
                body = self.rfile.read(length) if length else b""
                status, payload, extra = service.handle(
                    self.command, self.path, dict(self.headers.items()), body
                )
            raw = b"" if status == 204 else json.dumps(payload).encode("utf-8")
            self.send_response(status)
            if raw:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)
            # The route only: no query, header or body ever reaches the log.
            logger.info(
                "%s %s %d %.0fms",
                self.command, self.path.split("?", 1)[0], status, (time.monotonic() - started) * 1000,
            )

        do_GET = do_POST = do_PUT = do_OPTIONS = _any

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    return ThreadingHTTPServer((host, port), Handler)

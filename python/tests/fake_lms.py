"""A fake LMS built from contracts/activity-sdk.contract.json, served over real HTTP.

Routes, methods, query parameters, request fields (required, optional, forbidden), scopes,
response fields and the status of every error code all come from the contract, so the client is
tested against the schema, not against one Django build. Only the token endpoint is written by
hand: the contract lists it under ``not_in_v1`` (RFC 6749 client credentials, form body, HTTP
Basic). Anything the contract does not describe answers 404 and is recorded in ``unmatched``.
"""

from __future__ import annotations

import base64
import json
import re
import threading
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from conftest import context_dict

GENERIC_ERRORS = ("upstream_unavailable", "internal_error")


@dataclass
class Failure:
    code: str | None
    status: int
    raw: bytes | None
    headers: dict[str, str]


@dataclass
class Recorded:
    method: str
    path: str
    query: dict[str, list[str]]
    headers: dict[str, str]
    body: bytes
    endpoint: str | None


@dataclass
class FakeLms:
    contract: dict[str, Any]
    client_id: str = "evo_as_fake"
    client_secret: str = "evo_ass_fake-secret-never-logged"
    expires_in: int = 600
    granted_scopes: tuple[str, ...] = ()
    requests: list[Recorded] = field(default_factory=list)
    unmatched: list[str] = field(default_factory=list)
    issued_tokens: list[str] = field(default_factory=list)
    revoked_tokens: set[str] = field(default_factory=set)
    scores: dict[str, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.prefix = self.contract["api_prefix"]
        self.error_codes: dict[str, int] = self.contract["error_codes"]
        self.endpoints = {
            e["id"]: e for e in self.contract["endpoints"] if e["path"].startswith(self.prefix)
        }
        self.routes = [
            (e["method"], re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", e["path"]) + "$"), e)
            for e in self.endpoints.values()
        ]
        self.granted_scopes = self.granted_scopes or tuple(self.contract["scopes"])
        self._failures: dict[str, list[Failure]] = {}
        self._lock = threading.Lock()
        self.context = context_dict()
        self.verified_tokens: set[str] = set()
        self._token_scopes: dict[str, set[str]] = {}

    # --- Scripting ----------------------------------------------------------------------------

    def fail_next(
        self,
        endpoint: str,
        code: str | None = None,
        *,
        status: int | None = None,
        raw: bytes | None = None,
        times: int = 1,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Answer the next ``times`` calls of ``endpoint`` (an endpoint id or "token") with an error.

        A ``code`` must be one the contract lets that endpoint answer; its status comes from the
        contract. ``raw`` sends a body that is not ``ActivitySdkErrorOut``, with ``status``.
        """
        if code is not None:
            allowed = set(GENERIC_ERRORS)
            if endpoint == "token":
                allowed |= {"invalid_request", "invalid_credential", "service_suspended", "scope_forbidden"}
            else:
                allowed |= set(self.endpoints[endpoint]["error_codes"])
            assert code in allowed, f"contract: {endpoint} does not answer {code}"
            status = self.error_codes[code]
        assert status is not None
        failure = Failure(code, status, raw, headers or {})
        self._failures.setdefault(endpoint, []).extend([failure] * times)

    def calls(self, endpoint: str) -> list[Recorded]:
        return [r for r in self.requests if r.endpoint == endpoint]

    # --- Handling -----------------------------------------------------------------------------

    def handle(self, method: str, target: str, headers: dict[str, str], body: bytes):
        parts = urllib.parse.urlsplit(target)
        path, query = parts.path, urllib.parse.parse_qs(parts.query)
        endpoint, params = self._match(method, path)
        with self._lock:
            self.requests.append(Recorded(method, path, query, headers, body, endpoint))
            if endpoint is None:
                self.unmatched.append(f"{method} {target}")
                return 404, {"code": "not_in_contract", "detail": target, "errors": None}, {}
            queued = self._failures.get(endpoint)
            failure = queued.pop(0) if queued else None
        if failure is not None:
            if failure.raw is not None:
                return failure.status, failure.raw, failure.headers
            return failure.status, self._error_body(failure.code), failure.headers
        try:
            if endpoint == "token":
                return 200, self._token(headers, body), {"Cache-Control": "no-store"}
            self._authorize(endpoint, headers)
            data = self._request_body(endpoint, query, body)
            status = int(self.endpoints[endpoint]["response"]["status"])
            return status, self._respond(endpoint, params, data), {}
        except _Refusal as refusal:
            return self.error_codes[refusal.code], self._error_body(refusal.code), {}

    def _match(self, method: str, path: str) -> tuple[str | None, dict[str, str]]:
        if method == "POST" and path == self.prefix + "/token":
            return "token", {}
        for route_method, pattern, endpoint in self.routes:
            found = pattern.match(path)
            if found and route_method == method:
                return endpoint["id"], found.groupdict()
        return None, {}

    def _error_body(self, code: str | None) -> dict[str, Any]:
        return {"code": code, "detail": f"fake {code}", "errors": None}

    def _token(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        form = urllib.parse.parse_qs(body.decode("ascii"))
        if headers.get("content-type") != "application/x-www-form-urlencoded":
            raise _Refusal("invalid_request")
        if form.get("grant_type") != ["client_credentials"]:
            raise _Refusal("invalid_request")
        auth = headers.get("authorization", "")
        if not auth.startswith("Basic "):
            raise _Refusal("invalid_credential")
        client_id, _, secret = base64.b64decode(auth[6:]).decode().partition(":")
        if client_id != self.client_id or secret != self.client_secret:
            raise _Refusal("invalid_credential")
        requested = form.get("scope", [""])[0].split()
        if requested and not set(requested) <= set(self.granted_scopes):
            raise _Refusal("scope_forbidden")
        scopes = requested or list(self.granted_scopes)
        token = f"fake-access-token-{len(self.issued_tokens) + 1}"
        self.issued_tokens.append(token)
        self._token_scopes[token] = set(scopes)
        return {
            "access_token": token,
            "token_type": "Bearer",
            "expires_in": self.expires_in,
            "scope": " ".join(scopes),
        }

    def _authorize(self, endpoint: str, headers: dict[str, str]) -> None:
        auth = headers.get("authorization", "")
        token = auth[7:] if auth.startswith("Bearer ") else ""
        if token not in self.issued_tokens or token in self.revoked_tokens:
            raise _Refusal("invalid_credential")
        # The contract names the scope of each endpoint in its auth text.
        needed = re.findall(r"scope ([a-z]+:[a-z]+)", self.endpoints[endpoint]["auth"])
        assert needed, f"contract: no scope named for {endpoint}"
        if not set(needed) <= self._token_scopes[token]:
            raise _Refusal("scope_forbidden")

    def _request_body(self, endpoint: str, query: dict[str, list[str]], body: bytes) -> dict[str, Any]:
        spec = self.endpoints[endpoint]
        for name in spec.get("query", {}):
            if not query.get(name):
                raise _Refusal("invalid_request")
        request = spec["request"]
        if not request["required"] and not request["optional"]:
            if body:
                raise _Refusal("invalid_request")
            return {}
        try:
            data = json.loads(body)
        except ValueError:
            raise _Refusal("invalid_request") from None
        allowed = set(request["required"]) | set(request["optional"])
        if not isinstance(data, dict) or set(data) - allowed or set(request["required"]) - set(data):
            raise _Refusal("invalid_request")
        assert not set(data) & set(request["forbidden"])
        return data

    def _respond(self, endpoint: str, params: dict[str, str], data: dict[str, Any]) -> dict[str, Any]:
        now = datetime.now(timezone.utc).isoformat()
        if endpoint == "launch_session_verify":
            if data["launch_token"] in self.verified_tokens:
                raise _Refusal("launch_token_consumed")
            self.verified_tokens.add(data["launch_token"])
            out = dict(self.context)
        elif endpoint == "activity_context":
            out = dict(self.context)
        elif endpoint == "activity_progress":
            out = {
                "activity_id": params["activity_id"],
                "learner_id": data["learner_id"],
                "progress": data["progress"],
                "completed": data.get("completed", False),
                "recorded_at": now,
            }
        elif endpoint == "activity_score":
            key = data["submission_id"]
            previous = self.scores.get(key)
            if previous is not None and previous["request"] != data:
                raise _Refusal("idempotency_conflict")
            out = dict(previous["response"], replayed=True) if previous else {
                "activity_id": params["activity_id"],
                "learner_id": data["learner_id"],
                "submission_id": key,
                "score": data["score"],
                "max_score": "10.00",
                "recorded_at": now,
                "replayed": False,
            }
            self.scores.setdefault(key, {"request": data, "response": out})
        else:
            raise AssertionError(f"fake has no answer for {endpoint}")
        response = self.endpoints[endpoint]["response"]
        assert set(out) == set(response["fields"]), f"fake answer of {endpoint} drifts from the contract"
        for name, fields in response.get("nested", {}).items():
            assert set(out[name]) == set(fields)
        return out


class _Refusal(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def serve(fake: FakeLms) -> tuple[ThreadingHTTPServer, str]:
    class Handler(BaseHTTPRequestHandler):
        def _any(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            headers = {k.lower(): v for k, v in self.headers.items()}
            status, payload, extra = fake.handle(self.command, self.path, headers, body)
            raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            for name, value in extra.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(raw)

        do_GET = do_POST = do_PUT = _any

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"

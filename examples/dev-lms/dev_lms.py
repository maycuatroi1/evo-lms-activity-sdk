#!/usr/bin/env python3
"""A local stand-in for EVO LMS, to try an activity end to end without a real LMS.

It plays the two LMS parts an activity meets:

- the SDK endpoints of contract v1 your service calls (``POST /token``, verify, context,
  progress, score under ``/api/activity-sdk/v1``), with one fixed development credential;
- a class page on http://127.0.0.1:PORT/ that loads your frontend bundle in a sandboxed iframe
  from a second origin (PORT + 1), mints a launch ticket and hands it over with ``evo:init``, as
  the LMS does. The page shows what the bundle posts and the progress and scores your service
  wrote.

Standard library only, Python 3.10 or later. Everything lives in memory and is lost on exit. It is
for development: it checks the shape of what the service sends, not the LMS's permissions, and it
is no part of the contract. The real LMS is the reference.

    python dev_lms.py --bundle ../quiz/dist [--port 9000] [--config config.json]
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

API = "/api/activity-sdk/v1"
# Development credential: not a secret, it opens nothing but this process.
DEV_CLIENT_ID = "dev-client"
DEV_CLIENT_SECRET = "dev-secret"
SCOPES = ("context:read", "progress:write", "score:write")
TICKET_TTL = 600
TOKEN_TTL = 600

# Status of each contract v1 error code this fake can answer.
STATUS = {
    "invalid_request": 400,
    "invalid_credential": 401,
    "scope_forbidden": 403,
    "launch_token_not_found": 404,
    "activity_not_in_tenant": 404,
    "learner_not_in_session": 404,
    "launch_token_consumed": 409,
    "idempotency_conflict": 409,
    "launch_token_expired": 410,
    "type_not_scored": 422,
    "score_out_of_range": 422,
}

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class Refusal(Exception):
    def __init__(self, code: str, detail: str) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


class DevLms:
    """State and logic, without HTTP: ``api`` answers the SDK endpoints, ``launch`` mints a ticket."""

    def __init__(self, manifest: dict[str, Any], config: dict[str, Any], frontend_origin: str) -> None:
        self.manifest = manifest
        self.config = config
        self.frontend_origin = frontend_origin
        self.activity_id = str(uuid.uuid4())
        self.learner_id = str(uuid.uuid4())
        self.course_class_id = str(uuid.uuid4())
        self.lock = threading.Lock()
        self.tokens: dict[str, float] = {}
        self.tickets: dict[str, dict[str, Any]] = {}  # ticket -> {sid, exp, read_only, consumed}
        self.sessions: dict[str, bool] = {}  # verified launch_session_id -> read_only
        self.progress: list[dict[str, Any]] = []
        self.scores: dict[str, dict[str, Any]] = {}  # submission_id -> score body and answer

    # Class page side.

    def launch(self, read_only: bool = False) -> dict[str, Any]:
        sid = str(uuid.uuid4())
        now = int(time.time())
        claims = {
            "v": "1",
            "sid": sid,
            "act": self.activity_id,
            "lrn": self.learner_id,
            "role": "instructor" if read_only else "learner",
            "ro": read_only,
            "nonce": secrets.token_hex(16),
            "iat": now,
            "exp": now + TICKET_TTL,
        }
        token = f"elt1.{_b64url(json.dumps(claims).encode())}.{_b64url(secrets.token_bytes(32))}"
        with self.lock:
            self.tickets[token] = {"sid": sid, "exp": now + TICKET_TTL, "read_only": read_only, "consumed": False}
        entry = self.manifest.get("frontend_entry") or "index.html"
        return {
            "launch_session_id": sid,
            "activity_id": self.activity_id,
            "launch_token": token,
            "expires_at": datetime.fromtimestamp(now + TICKET_TTL, timezone.utc).isoformat(),
            "frontend_url": f"{self.frontend_origin}/{entry}",
            "read_only": read_only,
        }

    def records(self) -> dict[str, Any]:
        with self.lock:
            return {"progress": self.progress[-20:], "scores": [s["answer"] for s in self.scores.values()]}

    # SDK endpoints.

    def api(self, method: str, path: str, headers: dict[str, str], body: bytes) -> tuple[int, dict[str, Any]]:
        try:
            return 200, self._api(method, path, headers, body)
        except Refusal as refusal:
            return STATUS[refusal.code], {"code": refusal.code, "detail": refusal.detail}

    def _api(self, method: str, path: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        route = urlsplit(path)
        if method == "POST" and route.path == f"{API}/token":
            return self._token(headers, body)
        self._authorize(headers)
        if method == "POST" and route.path == f"{API}/launch-sessions/verify":
            data = self._json(body, required={"launch_token"})
            return self._verify(data["launch_token"])
        match = re.fullmatch(rf"{API}/activities/([^/]+)/(context|progress|score)", route.path)
        if not match:
            raise Refusal("invalid_request", f"{method} {route.path} is not an SDK endpoint of contract v1")
        if match.group(1) != self.activity_id:
            raise Refusal("activity_not_in_tenant", "no such activity")
        kind = match.group(2)
        if kind == "context" and method == "GET":
            sid = parse_qs(route.query).get("launch_session_id", [""])[0]
            self._session(sid)
            return self._context(sid, self.sessions[sid])
        if kind == "progress" and method == "PUT":
            data = self._json(body, required={"launch_session_id", "learner_id", "progress"}, optional={"completed"})
            self._learner(data)
            progress, completed = data["progress"], data.get("completed", False)
            if isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 100:
                raise Refusal("invalid_request", "progress must be an integer from 0 to 100")
            if not isinstance(completed, bool):
                raise Refusal("invalid_request", "completed must be a boolean")
            out = {
                "activity_id": self.activity_id,
                "learner_id": self.learner_id,
                "progress": progress,
                "completed": completed,
                "recorded_at": _now(),
            }
            with self.lock:
                self.progress.append(out)
            return out
        if kind == "score" and method == "PUT":
            data = self._json(
                body, required={"launch_session_id", "learner_id", "submission_id", "score"}, optional={"feedback"}
            )
            self._learner(data)
            return self._score(data)
        raise Refusal("invalid_request", f"{method} not allowed on {kind}")

    def _token(self, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        form = parse_qs(body.decode("ascii", "replace"))
        if form.get("grant_type") != ["client_credentials"]:
            raise Refusal("invalid_request", "grant_type must be client_credentials")
        auth = headers.get("authorization", "")
        try:
            client_id, _, secret = base64.b64decode(auth[6:], validate=True).decode().partition(":")
        except ValueError:
            client_id = secret = ""
        if not auth.startswith("Basic "):
            client_id = secret = ""
        if not secrets.compare_digest(client_id, DEV_CLIENT_ID) or not secrets.compare_digest(secret, DEV_CLIENT_SECRET):
            raise Refusal("invalid_credential", "unknown client; the dev LMS takes dev-client / dev-secret")
        requested = form.get("scope", [""])[0].split()
        if requested and not set(requested) <= set(SCOPES):
            raise Refusal("scope_forbidden", "unknown scope")
        token = "dev-access-" + secrets.token_urlsafe(24)
        with self.lock:
            self.tokens[token] = time.time() + TOKEN_TTL
        return {"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_TTL, "scope": " ".join(requested or SCOPES)}

    def _authorize(self, headers: dict[str, str]) -> None:
        auth = headers.get("authorization", "")
        with self.lock:
            expiry = self.tokens.get(auth[7:]) if auth.startswith("Bearer ") else None
        if expiry is None or expiry < time.time():
            raise Refusal("invalid_credential", "missing, unknown or expired access token")

    def _verify(self, token: Any) -> dict[str, Any]:
        with self.lock:
            ticket = self.tickets.get(token) if isinstance(token, str) else None
            if ticket is None:
                raise Refusal("launch_token_not_found", "unknown launch ticket")
            if ticket["consumed"]:
                raise Refusal("launch_token_consumed", "the launch ticket was already used")
            if ticket["exp"] < time.time():
                raise Refusal("launch_token_expired", "the launch ticket expired")
            ticket["consumed"] = True
            self.sessions[ticket["sid"]] = ticket["read_only"]
        return self._context(ticket["sid"], ticket["read_only"])

    def _context(self, sid: str, read_only: bool) -> dict[str, Any]:
        supports_score = self.manifest.get("supports_score") is True
        max_score = self.manifest.get("max_score")
        return {
            "launch_session_id": sid,
            "read_only": read_only,
            "activity": {
                "id": self.activity_id,
                "type_key": self.manifest.get("type_key"),
                "package_version": self.manifest.get("version"),
                "title": f"{self.manifest.get('label_vi', 'Hoạt động')} (dev)",
                "config": self.config,
                "is_graded": supports_score,
                "max_score": f"{Decimal(str(max_score)):.2f}" if supports_score and max_score is not None else None,
            },
            "learner": {"id": self.learner_id, "display_name": "Học viên thử"},
            "course_class": {"id": self.course_class_id, "code": "DEV-01"},
            "attempt": {"index": 1, "remaining": None, "deadline_at": None},
        }

    def _session(self, sid: Any) -> None:
        if not isinstance(sid, str):
            raise Refusal("invalid_request", "launch_session_id must be a string")
        with self.lock:
            known = sid in self.sessions
        if not known:
            raise Refusal("learner_not_in_session", "no verified launch session with this id")

    def _learner(self, data: dict[str, Any]) -> None:
        self._session(data["launch_session_id"])
        if data["learner_id"] != self.learner_id:
            raise Refusal("learner_not_in_session", "learner_id is not the learner of this session")

    def _score(self, data: dict[str, Any]) -> dict[str, Any]:
        if self.manifest.get("supports_score") is not True:
            raise Refusal("type_not_scored", "the manifest says supports_score: false")
        submission_id = data["submission_id"]
        if not isinstance(submission_id, str) or not UUID_RE.match(submission_id):
            raise Refusal("invalid_request", "submission_id must be a UUID")
        try:
            score = Decimal(str(data["score"]))
        except InvalidOperation:
            raise Refusal("invalid_request", "score must be a decimal") from None
        if not score.is_finite() or score < 0 or score != score.quantize(Decimal("0.01")):
            raise Refusal("invalid_request", "score must be >= 0 with at most 2 decimal places")
        max_score = Decimal(str(self.manifest.get("max_score")))
        if score > max_score:
            raise Refusal("score_out_of_range", f"score {score} is above max_score {max_score}")
        feedback = data.get("feedback")
        if feedback is not None and (not isinstance(feedback, str) or len(feedback) > 5000):
            raise Refusal("invalid_request", "feedback must be a string of at most 5000 characters")
        with self.lock:
            earlier = self.scores.get(submission_id)
            if earlier is not None:
                if earlier["body"] != data:
                    raise Refusal("idempotency_conflict", "submission_id was sent before with another body")
                return {**earlier["answer"], "replayed": True}
            answer = {
                "activity_id": self.activity_id,
                "learner_id": self.learner_id,
                "submission_id": submission_id,
                "score": f"{score:.2f}",
                "max_score": f"{max_score:.2f}",
                "recorded_at": _now(),
                "replayed": False,
            }
            self.scores[submission_id] = {"body": data, "answer": answer}
        return answer

    @staticmethod
    def _json(body: bytes, *, required: set[str], optional: set[str] = frozenset()) -> dict[str, Any]:
        try:
            data = json.loads(body or b"null")
        except ValueError:
            raise Refusal("invalid_request", "body is not JSON") from None
        if not isinstance(data, dict):
            raise Refusal("invalid_request", "body must be a JSON object")
        missing = sorted(required - data.keys())
        extra = sorted(data.keys() - required - optional)
        if missing or extra:
            raise Refusal("invalid_request", f"missing {missing}, unknown {extra}")
        return data


CLASS_PAGE = """<!doctype html>
<html lang="vi">
<head>
<meta charset="utf-8">
<title>Dev LMS: __TITLE__</title>
<style>
  body { font-family: system-ui, sans-serif; margin: 0; display: grid; grid-template-columns: minmax(0, 2fr) minmax(0, 1fr); min-height: 100vh; }
  main { padding: 16px; } aside { padding: 16px; background: #f3f5f8; font-size: 13px; overflow: auto; }
  iframe { width: 100%; border: 1px solid #c9d0da; border-radius: 8px; height: 200px; }
  pre { white-space: pre-wrap; word-break: break-all; margin: 0 0 4px; }
  button, label { margin-right: 8px; }
</style>
</head>
<body>
<main>
  <h1>__TITLE__</h1>
  <p>
    <button id="reopen" type="button">Mở lại (vé mới)</button>
    <button id="theme" type="button">Đổi sáng/tối</button>
    <label><input id="readonly" type="checkbox"> Chỉ xem (giảng viên)</label>
  </p>
  <p id="state">Đang chờ evo:hello của gói...</p>
  <iframe id="frame" title="Hoạt động" sandbox="allow-scripts allow-forms allow-popups allow-same-origin"></iframe>
</main>
<aside>
  <h2>Gói gửi lên trang</h2><div id="log"></div>
  <h2>Service ghi vào LMS</h2><pre id="records">-</pre>
</aside>
<script>
const FRONTEND_ORIGIN = __FRONTEND_ORIGIN__;
const frame = document.getElementById("frame");
const stateLine = document.getElementById("state");
let theme = "light";
let launch = null;
let sent = false;

function log(text) {
  const line = document.createElement("pre");
  line.textContent = new Date().toLocaleTimeString() + " " + text;
  document.getElementById("log").prepend(line);
}

async function open() {
  sent = false;
  const answer = await fetch("/dev/launch", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({read_only: document.getElementById("readonly").checked}),
  });
  launch = await answer.json();
  stateLine.textContent = "Phiên " + launch.launch_session_id + (launch.read_only ? " (chỉ xem)" : "");
  frame.src = launch.frontend_url;  // no ticket in the URL
}

function post(type, payload) {
  frame.contentWindow.postMessage({v: 1, type, payload}, FRONTEND_ORIGIN);
}

window.addEventListener("message", (event) => {
  if (event.source !== frame.contentWindow || event.origin !== FRONTEND_ORIGIN) return;
  const message = event.data;
  if (!message || message.v !== 1 || typeof message.type !== "string" || !message.type.startsWith("evo:")) return;
  if (message.type !== "evo:resize") log(message.type + " " + JSON.stringify(message.payload));
  if (message.type === "evo:hello" && launch && !sent) {
    sent = true;
    post("evo:init", {launch_token: launch.launch_token, locale: "vi", read_only: launch.read_only, theme});
  }
  if (message.type === "evo:resize") frame.style.height = Math.min(message.payload.height, 100000) + "px";
});

document.getElementById("reopen").addEventListener("click", open);
document.getElementById("theme").addEventListener("click", () => {
  theme = theme === "light" ? "dark" : "light";
  post("evo:theme", {theme});
});
setInterval(async () => {
  const answer = await fetch("/dev/records");
  document.getElementById("records").textContent = JSON.stringify(await answer.json(), null, 2);
}, 1500);
open();
</script>
</body>
</html>
"""


def _handler(lms: DevLms, page: bytes | None, bundle: Path | None) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "dev-lms"

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: dict[str, Any]) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")

        def _body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if 0 < length <= 1 << 20 else b""

        def _any(self) -> None:
            path = urlsplit(self.path).path
            if bundle is not None:
                return self._static(path)
            if path.startswith(API + "/"):
                headers = {k.lower(): v for k, v in self.headers.items()}
                status, data = lms.api(self.command, self.path, headers, self._body())
                return self._json(status, data)
            if self.command == "GET" and path == "/":
                return self._send(200, page or b"", "text/html; charset=utf-8")
            if self.command == "POST" and path == "/dev/launch":
                try:
                    options = json.loads(self._body() or b"{}")
                except ValueError:
                    options = {}
                return self._json(201, lms.launch(read_only=options.get("read_only") is True))
            if self.command == "GET" and path == "/dev/records":
                return self._json(200, lms.records())
            self._json(404, {"code": "invalid_request", "detail": f"no route {self.command} {path}"})

        def _static(self, path: str) -> None:
            target = (bundle / path.lstrip("/")).resolve()
            if self.command != "GET" or not target.is_file() or bundle not in target.parents:
                return self._send(404, b"not found", "text/plain")
            content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
            if target.suffix in (".js", ".mjs"):
                content_type = "text/javascript"
            self._send(200, target.read_bytes(), content_type)

        do_GET = do_POST = do_PUT = _any

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Method, path and status only: never a header or a body.
            print(f"dev-lms: {self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}", flush=True)

    return Handler


def start(
    bundle: Path, *, host: str = "127.0.0.1", port: int = 9000, config: dict[str, Any] | None = None
) -> tuple[DevLms, ThreadingHTTPServer, ThreadingHTTPServer]:
    """Start the LMS and class page on ``port`` and the bundle on ``port + 1`` (both 0: any free port)."""
    bundle = bundle.resolve()
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    files = ThreadingHTTPServer((host, port + 1 if port else 0), _handler(None, None, bundle))  # type: ignore[arg-type]
    frontend_origin = f"http://{host}:{files.server_address[1]}"
    lms = DevLms(manifest, config or {}, frontend_origin)
    title = f"{manifest.get('label_vi', manifest.get('type_key'))} {manifest.get('version')}"
    page = (
        CLASS_PAGE.replace("__TITLE__", title.replace("<", "&lt;"))
        .replace("__FRONTEND_ORIGIN__", json.dumps(frontend_origin))
        .encode()
    )
    api = ThreadingHTTPServer((host, port), _handler(lms, page, None))
    for server in (files, api):
        threading.Thread(target=server.serve_forever, daemon=True).start()
    return lms, api, files


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--bundle", required=True, type=Path, help="built bundle directory, with manifest.json")
    parser.add_argument("--port", type=int, default=9000, help="LMS and class page; the bundle gets PORT + 1")
    parser.add_argument("--config", type=Path, help="JSON file: the activity's config, as an instructor saved it")
    args = parser.parse_args()
    if not (args.bundle / "manifest.json").is_file():
        parser.error(f"no manifest.json in {args.bundle}: build the bundle first")
    config = json.loads(args.config.read_text(encoding="utf-8")) if args.config else {}
    lms, api, files = start(args.bundle, port=args.port, config=config)
    base = f"http://127.0.0.1:{api.server_address[1]}"
    print(f"dev-lms: LMS API      {base}{API}", flush=True)
    print(f"dev-lms: class page   {base}/", flush=True)
    print(f"dev-lms: bundle       {lms.frontend_origin}/", flush=True)
    print(f"dev-lms: credential   EVO_LMS_CLIENT_ID={DEV_CLIENT_ID} EVO_LMS_CLIENT_SECRET={DEV_CLIENT_SECRET}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

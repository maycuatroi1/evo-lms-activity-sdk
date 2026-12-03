"""``ActivityService``: the routes of js/PROTOCOL.md, against the fake LMS built from the contract."""

from __future__ import annotations

import json
import threading
import uuid
from typing import Any

import pytest
from conftest import context_dict
from fake_lms import FakeLms, serve
from test_activity import Flashcards
from test_manifest import manifest

from evo_lms_activity_sdk import ActivityService, LmsClient, make_server
from evo_lms_activity_sdk.client import API_PREFIX

BUNDLE_ORIGIN = "https://pkg.example.com"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def fake(contract):
    lms = FakeLms(contract)
    server, url = serve(lms)
    lms.url = url
    yield lms
    server.shutdown()
    server.server_close()
    assert not lms.unmatched, f"service called routes the contract does not have: {lms.unmatched}"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def service(fake, clock) -> ActivityService:
    lms = LmsClient(fake.url, fake.client_id, fake.client_secret, max_retries=0, sleep=lambda s: None)
    return ActivityService(
        Flashcards(), lms, manifest(), cors_origins=[BUNDLE_ORIGIN], session_ttl=60, clock=clock
    )


def call(service, method, path, body=None, token=None, **headers) -> tuple[int, dict[str, Any], dict]:
    if token:
        headers["Authorization"] = f"Bearer {token}"
    raw = b"" if body is None else json.dumps(body).encode()
    return service.handle(method, path, headers, raw)


def launch(service) -> dict[str, Any]:
    status, data, _ = call(service, "POST", "/launch", {"launch_token": f"elt1.{uuid.uuid4()}"})
    assert status == 200, data
    return data


def submit_body(**payload) -> dict[str, Any]:
    return {"submission_id": str(uuid.uuid4()), "payload": payload or {"seen": 10, "right": 8}}


def test_launch_verifies_the_ticket_and_runs_on_launch(service, fake):
    data = launch(service)
    assert data["context"] == fake.context
    assert data["state"] == {"cards": 10, "seen": 0}
    assert data["progress"] == 0
    assert len(data["session_token"]) >= 40
    assert len(fake.calls("launch_session_verify")) == 1


def test_launch_passes_on_the_lms_code(service, fake):
    fake.fail_next("launch_session_verify", "launch_token_expired")
    status, data, _ = call(service, "POST", "/launch", {"launch_token": "elt1.x"})
    assert (status, data["code"]) == (410, "launch_token_expired")


@pytest.mark.parametrize(
    "body", [None, {}, {"launch_token": ""}, {"launch_token": "elt1.x", "extra": 1}, [1]]
)
def test_launch_refuses_a_bad_body(service, body):
    status, data, _ = call(service, "POST", "/launch", body)
    assert (status, data["code"]) == (400, "invalid_request")


def test_state_keeps_the_state(service):
    token = launch(service)["session_token"]
    status, data, _ = call(service, "PUT", "/state", {"state": {"seen": 3}, "progress": 30}, token)
    assert (status, data) == (200, {"saved": True, "progress": 30})
    status, data, _ = call(service, "PUT", "/state", {"state": {"seen": 3}, "progress": 101}, token)
    assert (status, data["code"]) == (400, "invalid_request")


def test_submit_writes_progress_and_score(service, fake):
    token = launch(service)["session_token"]
    body = submit_body()
    status, data, _ = call(service, "POST", "/submit", body, token)
    assert status == 200, data
    assert data == {"progress": 100, "completed": True, "state": {}, "score": "8.00", "feedback": "Tốt lắm"}
    progress = json.loads(fake.calls("activity_progress")[0].body)
    assert progress["progress"] == 100 and progress["completed"] is True
    assert progress["learner_id"] == fake.context["learner"]["id"]
    score = json.loads(fake.calls("activity_score")[0].body)
    assert score["submission_id"] == body["submission_id"] and score["score"] == "8.00"


def test_submit_not_complete_writes_no_score(service, fake):
    token = launch(service)["session_token"]
    status, data, _ = call(service, "POST", "/submit", submit_body(seen=4, right=2), token)
    assert (status, data["progress"], data["completed"]) == (200, 40, False)
    assert "score" not in data
    assert not fake.calls("activity_score")


def test_resent_submission_gets_the_first_answer(service, fake):
    token = launch(service)["session_token"]
    body = submit_body()
    first = call(service, "POST", "/submit", body, token)
    assert call(service, "POST", "/submit", body, token) == first
    assert len(fake.calls("activity_score")) == 1
    other = dict(body, payload={"seen": 10, "right": 9})
    status, data, _ = call(service, "POST", "/submit", other, token)
    assert (status, data["code"]) == (409, "idempotency_conflict")


def test_resend_after_relaunch_gets_the_first_answer(service, fake):
    # The JS SDK resends an unanswered draft at the next launch, with the same submission_id.
    token = launch(service)["session_token"]
    body = submit_body()
    first = call(service, "POST", "/submit", body, token)
    assert first[0] == 200
    fake.context = context_dict(launch_session_id=str(uuid.uuid4()))
    token = launch(service)["session_token"]
    assert call(service, "POST", "/submit", body, token) == first
    assert len(fake.calls("activity_score")) == 1
    assert len(fake.calls("activity_progress")) == 1


def test_another_learner_may_use_the_same_submission_id(service, fake):
    # Not complete, so no score: the fake LMS keys scores by submission_id alone.
    body = submit_body(seen=4, right=2)
    assert call(service, "POST", "/submit", body, launch(service)["session_token"])[0] == 200
    fake.context = context_dict(
        launch_session_id=str(uuid.uuid4()),
        learner={"id": str(uuid.uuid4()), "display_name": "Trần Thị B"},
    )
    assert call(service, "POST", "/submit", body, launch(service)["session_token"])[0] == 200
    assert len(fake.calls("activity_progress")) == 2


def test_answers_expire_with_the_session_ttl(service, fake, clock):
    body = submit_body(seen=4, right=2)
    assert call(service, "POST", "/submit", body, launch(service)["session_token"])[0] == 200
    clock.now += 61
    assert call(service, "POST", "/submit", body, launch(service)["session_token"])[0] == 200
    assert len(fake.calls("activity_progress")) == 2


def test_score_above_max_answers_the_contract_code(service, fake):
    token = launch(service)["session_token"]
    status, data, _ = call(service, "POST", "/submit", submit_body(seen=10, right=11), token)
    assert (status, data["code"]) == (422, "score_out_of_range")
    assert not fake.calls("activity_progress")


def test_revoked_package_turns_the_session_read_only(service, fake):
    token = launch(service)["session_token"]
    fake.fail_next("activity_score", "package_version_revoked")
    status, data, _ = call(service, "POST", "/submit", submit_body(), token)
    assert (status, data["code"]) == (409, "package_version_revoked")
    status, data, _ = call(service, "PUT", "/state", {"state": {}}, token)
    assert (status, data["code"]) == (409, "package_version_revoked")


def test_read_only_launch_accepts_no_write(service, fake):
    fake.context = context_dict(read_only=True)
    token = launch(service)["session_token"]
    status, data, _ = call(service, "POST", "/submit", submit_body(), token)
    assert (status, data["code"]) == (409, "package_version_revoked")
    assert not fake.calls("activity_progress")


def test_lms_refusing_the_service_credential_is_not_the_bundles_session(service, fake):
    token = launch(service)["session_token"]
    fake.fail_next("activity_progress", "scope_forbidden")
    status, data, _ = call(service, "POST", "/submit", submit_body(), token)
    assert (status, data["code"]) == (500, "internal_error")


@pytest.mark.parametrize("auth", [None, "Bearer ", "Basic abc", "Bearer not-a-session"])
def test_writes_need_a_session_token(service, auth):
    headers = {} if auth is None else {"Authorization": auth}
    status, data, _ = service.handle("POST", "/submit", headers, json.dumps(submit_body()).encode())
    assert (status, data["code"]) == (401, "invalid_credential")


def test_session_expires(service, clock):
    token = launch(service)["session_token"]
    clock.now += 61
    status, data, _ = call(service, "PUT", "/state", {"state": {}}, token)
    assert (status, data["code"]) == (401, "invalid_credential")


def test_unknown_route_and_method(service):
    assert call(service, "GET", "/nope")[0] == 404
    status, data, _ = call(service, "GET", "/launch")
    assert (status, data["code"]) == (405, "invalid_request")


def test_cors_answers_the_bundle_origin_only(service):
    status, _, headers = call(service, "OPTIONS", "/submit", Origin=BUNDLE_ORIGIN)
    assert status == 204
    assert headers["Access-Control-Allow-Origin"] == BUNDLE_ORIGIN
    assert headers["Access-Control-Allow-Methods"] == "POST, OPTIONS"
    assert "authorization" in headers["Access-Control-Allow-Headers"]
    assert "Access-Control-Allow-Credentials" not in headers
    _, _, headers = call(service, "OPTIONS", "/submit", Origin="https://evil.example.com")
    assert "Access-Control-Allow-Origin" not in headers


def test_hook_crash_answers_internal_error_without_details(service, caplog):
    token = launch(service)["session_token"]
    status, data, _ = call(service, "POST", "/submit", submit_body(other=1), token)
    assert (status, data) == (500, {"code": "internal_error", "detail": "the activity service failed", "errors": None})


def test_nothing_secret_reaches_the_log(service, fake, caplog):
    caplog.set_level("DEBUG")
    ticket = "elt1.ticket-never-logged"
    _, data, _ = call(service, "POST", "/launch", {"launch_token": ticket})
    token = data["session_token"]
    call(service, "POST", "/submit", submit_body(), token)
    text = caplog.text
    for secret in (ticket, token, fake.client_secret, *fake.issued_tokens):
        assert secret not in text


def test_http_server_answers_over_the_wire(service):
    import urllib.request

    server = make_server(service, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        with urllib.request.urlopen(f"{url}/healthz", timeout=5) as response:
            assert json.loads(response.read()) == {"status": "ok", "type_key": "flashcard", "version": "1.2.0"}
            assert response.headers["Cache-Control"] == "no-store"
    finally:
        server.shutdown()
        server.server_close()


@pytest.mark.parametrize("length", ["-1", "abc", "1e3"])
def test_bad_content_length_answers_400_at_once(service, length):
    import socket

    server = make_server(service, "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with socket.create_connection(server.server_address[:2], timeout=5) as sock:
            sock.sendall(
                f"POST /launch HTTP/1.1\r\nHost: x\r\nContent-Length: {length}\r\n\r\n".encode()
            )
            chunks = []
            while chunk := sock.recv(4096):
                chunks.append(chunk)
            reply = b"".join(chunks).decode()
        assert reply.startswith("HTTP/1.0 400") or reply.startswith("HTTP/1.1 400"), reply
        assert '"code": "invalid_request"' in reply
    finally:
        server.shutdown()
        server.server_close()


def test_api_prefix_is_not_served(service):
    # The service has its own routes; the LMS routes live on the LMS.
    assert call(service, "POST", f"{API_PREFIX}/launch-sessions/verify", {})[0] == 404

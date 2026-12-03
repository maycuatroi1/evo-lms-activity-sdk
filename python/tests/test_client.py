"""``LmsClient`` against a fake LMS built from contracts/activity-sdk.contract.json."""

from __future__ import annotations

import json
import logging
import threading
import uuid
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fake_lms import FakeLms, serve

from evo_lms_activity_sdk import (
    ERROR_CODES,
    ActivityContext,
    ContractError,
    Grade,
    LmsApiError,
    LmsClient,
)
from evo_lms_activity_sdk.client import API_PREFIX, ENV_CLIENT_SECRET

ACTIVITY_ID = "8a3c1e52-55b4-4a52-9b2c-0d7f3a1e9f10"
SESSION_ID = "0f5d7c1a-7c39-4a7e-8f8e-2b1a0c9d4e11"
LEARNER_ID = "b8e0c6f4-1d2a-4f6b-9a3e-5c7d8e9f0a12"

SERVICE_ENDPOINTS = ("activity_context", "activity_progress", "activity_score")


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
    assert not lms.unmatched, f"client called routes the contract does not have: {lms.unmatched}"


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def client(fake, sleeps, clock) -> LmsClient:
    return LmsClient(
        fake.url, fake.client_id, fake.client_secret, clock=clock, sleep=sleeps.append, timeout=5
    )


def _progress(client: LmsClient, **overrides):
    args = {"launch_session_id": SESSION_ID, "learner_id": LEARNER_ID, "progress": 40}
    args.update(overrides)
    return client.put_progress(ACTIVITY_ID, **args)


def _score(client: LmsClient, submission_id: str, grade: Grade):
    return client.put_score(
        ACTIVITY_ID,
        grade,
        launch_session_id=SESSION_ID,
        learner_id=LEARNER_ID,
        submission_id=submission_id,
    )


def _endpoint(contract, endpoint_id):
    return next(e for e in contract["endpoints"] if e["id"] == endpoint_id)


# --- Routes follow the contract -----------------------------------------------------------------


def test_api_prefix_matches_contract(contract):
    assert API_PREFIX == contract["api_prefix"]


def test_service_endpoints_reach_their_contract_routes(fake, client):
    context = client.get_context(ACTIVITY_ID, SESSION_ID)
    progress = _progress(client, progress=55, completed=True)
    score = _score(client, str(uuid.uuid4()), Grade(score="8.5", feedback="Tốt"))

    assert isinstance(context, ActivityContext)
    assert str(context.activity.id) == ACTIVITY_ID
    assert context.activity.max_score == Decimal("10.00")
    assert (progress.progress, progress.completed) == (55, True)
    assert str(progress.activity_id) == ACTIVITY_ID
    assert score.score == Decimal("8.50") and score.replayed is False
    for endpoint in SERVICE_ENDPOINTS:
        assert len(fake.calls(endpoint)) == 1, endpoint
    assert fake.calls("activity_context")[0].query == {"launch_session_id": [SESSION_ID]}
    assert json.loads(fake.calls("activity_score")[0].body)["score"] == "8.50"


def test_verify_launch_returns_context(fake, client):
    context = client.verify_launch("elt1.e30.abc")
    assert str(context.launch_session_id) == SESSION_ID
    with pytest.raises(LmsApiError) as caught:
        client.verify_launch("elt1.e30.abc")
    assert caught.value.code == "launch_token_consumed"
    assert caught.value.status == 409


def test_score_replay_and_idempotency_conflict(client):
    submission = str(uuid.uuid4())
    first = _score(client, submission, Grade(score=7))
    again = _score(client, submission, Grade(score=7))
    assert again.replayed is True and again.recorded_at == first.recorded_at
    with pytest.raises(LmsApiError) as caught:
        _score(client, submission, Grade(score=9))
    assert caught.value.code == "idempotency_conflict"


def test_bad_input_raises_before_any_call(fake, client):
    with pytest.raises(ContractError) as caught:
        _progress(client, progress=101)
    assert caught.value.code == "invalid_request"
    with pytest.raises(ContractError):
        client.get_context("not-a-uuid", SESSION_ID)
    with pytest.raises(TypeError):
        client.put_score(ACTIVITY_ID, {"score": 1}, launch_session_id=SESSION_ID,
                         learner_id=LEARNER_ID, submission_id=str(uuid.uuid4()))
    assert fake.requests == []


# --- Token ----------------------------------------------------------------------------------------


def test_token_uses_client_credentials_and_is_reused(fake, client):
    client.get_context(ACTIVITY_ID, SESSION_ID)
    _progress(client)
    (token_call,) = fake.calls("token")
    assert token_call.headers["authorization"].startswith("Basic ")
    assert token_call.headers["content-type"] == "application/x-www-form-urlencoded"
    assert token_call.body == b"grant_type=client_credentials"
    for endpoint in ("activity_context", "activity_progress"):
        assert fake.calls(endpoint)[0].headers["authorization"] == "Bearer fake-access-token-1"


def test_token_refreshed_before_it_expires(fake, client, clock):
    fake.expires_in = 60
    client.get_context(ACTIVITY_ID, SESSION_ID)
    clock.now += 20
    client.get_context(ACTIVITY_ID, SESSION_ID)
    assert len(fake.calls("token")) == 1
    clock.now += 15  # within 30 s of expiry
    client.get_context(ACTIVITY_ID, SESSION_ID)
    assert len(fake.calls("token")) == 2
    assert fake.calls("activity_context")[-1].headers["authorization"] == "Bearer fake-access-token-2"


def test_refused_token_is_replaced_once(fake, client):
    client.get_context(ACTIVITY_ID, SESSION_ID)
    fake.revoked_tokens.add("fake-access-token-1")  # secret rotated: the old token ends early
    client.get_context(ACTIVITY_ID, SESSION_ID)
    assert len(fake.calls("token")) == 2

    fake.fail_next("activity_context", "invalid_credential", times=2)
    with pytest.raises(LmsApiError) as caught:
        client.get_context(ACTIVITY_ID, SESSION_ID)
    assert (caught.value.code, caught.value.status) == ("invalid_credential", 401)
    assert len(fake.calls("token")) == 3


def test_wrong_secret_raises_invalid_credential(fake, sleeps):
    client = LmsClient(fake.url, fake.client_id, "evo_ass_wrong", sleep=sleeps.append)
    with pytest.raises(LmsApiError) as caught:
        client.get_context(ACTIVITY_ID, SESSION_ID)
    assert (caught.value.code, caught.value.status) == ("invalid_credential", 401)
    assert len(fake.calls("token")) == 1
    assert fake.calls("activity_context") == []
    assert sleeps == []


def test_scope_asked_for_is_sent_and_enforced(fake, sleeps):
    client = LmsClient(
        fake.url, fake.client_id, fake.client_secret, scope="context:read", sleep=sleeps.append
    )
    client.get_context(ACTIVITY_ID, SESSION_ID)
    assert fake.calls("token")[0].body == b"grant_type=client_credentials&scope=context%3Aread"
    with pytest.raises(LmsApiError) as caught:
        _progress(client)
    assert (caught.value.code, caught.value.status) == ("scope_forbidden", 403)


# --- Errors and retries ---------------------------------------------------------------------------


def _codes(contract):
    for endpoint in SERVICE_ENDPOINTS:
        for code in _endpoint(contract, endpoint)["error_codes"]:
            if code != "invalid_credential":  # refreshed once first, covered above
                yield endpoint, code


CALLS = {
    "activity_context": lambda c: c.get_context(ACTIVITY_ID, SESSION_ID),
    "activity_progress": _progress,
    "activity_score": lambda c: _score(c, str(uuid.uuid4()), Grade(score=5)),
}


def test_every_contract_error_code_reaches_the_caller(contract, fake, client):
    for endpoint, code in _codes(contract):
        fake.fail_next(endpoint, code)
        with pytest.raises(LmsApiError) as caught:
            CALLS[endpoint](client)
        assert caught.value.code == code, (endpoint, code)
        assert caught.value.status == ERROR_CODES[code]
        assert caught.value.code in contract["error_codes"]


def test_unknown_code_added_later_comes_through(fake, client):
    fake.fail_next("activity_context", status=404, raw=b'{"code":"tenant_not_bound","detail":"x"}')
    with pytest.raises(LmsApiError) as caught:
        client.get_context(ACTIVITY_ID, SESSION_ID)
    assert caught.value.code == "tenant_not_bound"


def test_retry_with_backoff_then_success(fake, client, sleeps):
    fake.fail_next("activity_progress", "upstream_unavailable", times=2)
    record = _progress(client)
    assert record.progress == 40
    assert len(fake.calls("activity_progress")) == 3
    assert len(sleeps) == 2
    # Exponential: the second wait's range starts where the first one's ends.
    assert 0.25 <= sleeps[0] <= 0.5 <= sleeps[1] <= 1.0


def test_retry_gives_up_with_the_contract_code(fake, client, sleeps):
    fake.fail_next("activity_score", status=503, raw=b"<html>busy</html>", times=10)
    with pytest.raises(LmsApiError) as caught:
        _score(client, str(uuid.uuid4()), Grade(score=1))
    assert (caught.value.code, caught.value.status) == ("upstream_unavailable", 503)
    assert len(fake.calls("activity_score")) == client.max_retries + 1
    assert len(sleeps) == client.max_retries


def test_retry_after_header_is_honoured(fake, client, sleeps):
    fake.fail_next("activity_context", status=429, raw=b"", headers={"Retry-After": "2"})
    client.get_context(ACTIVITY_ID, SESSION_ID)
    assert sleeps == [2.0]


def test_client_errors_and_500_are_not_retried(fake, client, sleeps):
    fake.fail_next("activity_progress", "learner_not_in_session")
    with pytest.raises(LmsApiError):
        _progress(client)
    fake.fail_next("activity_progress", "internal_error")
    with pytest.raises(LmsApiError) as caught:
        _progress(client)
    assert caught.value.status == 500
    assert len(fake.calls("activity_progress")) == 2
    assert sleeps == []


def test_verify_launch_is_not_retried(fake, client, sleeps):
    fake.fail_next("launch_session_verify", status=502, raw=b"bad gateway")
    with pytest.raises(LmsApiError) as caught:
        client.verify_launch("elt1.e30.abc")
    assert caught.value.code == "upstream_unavailable"
    assert len(fake.calls("launch_session_verify")) == 1
    assert sleeps == []


def test_unreachable_lms_is_retried_then_upstream_unavailable(sleeps):
    def refuse(method, url, headers, body, timeout):
        raise ConnectionRefusedError("refused")

    client = LmsClient(
        "https://lms.example.com", "evo_as_x", "evo_ass_x", transport=refuse, sleep=sleeps.append
    )
    with pytest.raises(LmsApiError) as caught:
        client.get_context(ACTIVITY_ID, SESSION_ID)
    assert caught.value.code == "upstream_unavailable"
    assert caught.value.status is None
    assert len(sleeps) == client.max_retries


@pytest.mark.parametrize("endpoint", ["token", "activity_context"])
def test_redirect_is_not_followed_and_credentials_stay_home(fake, client, endpoint):
    seen: list[dict[str, str]] = []

    class Elsewhere(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            seen.append({k.lower(): v for k, v in self.headers.items()})
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        do_POST = do_GET

        def log_message(self, format, *args):  # noqa: A002
            pass

    other = HTTPServer(("127.0.0.1", 0), Elsewhere)
    threading.Thread(target=other.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True).start()
    try:
        location = f"http://127.0.0.1:{other.server_address[1]}/steal"
        fake.fail_next(endpoint, status=302, raw=b"", headers={"Location": location})
        with pytest.raises(LmsApiError) as caught:
            client.get_context(ACTIVITY_ID, SESSION_ID)
        assert (caught.value.code, caught.value.status) == ("internal_error", 302)
        assert seen == []
    finally:
        other.shutdown()
        other.server_close()


# --- Configuration and secrets --------------------------------------------------------------------


def test_from_env(fake):
    env = {
        "EVO_LMS_BASE_URL": fake.url,
        "EVO_LMS_CLIENT_ID": fake.client_id,
        "EVO_LMS_CLIENT_SECRET": fake.client_secret,
        "EVO_LMS_SCOPE": "context:read",
        "EVO_LMS_TIMEOUT_SECONDS": "3.5",
        "EVO_LMS_MAX_RETRIES": "1",
    }
    client = LmsClient.from_env(env)
    assert (client.base_url, client.scope, client.timeout, client.max_retries) == (
        fake.url, "context:read", 3.5, 1,
    )
    assert client.get_context(ACTIVITY_ID, SESSION_ID).learner.display_name == "Nguyễn Văn A"


def test_from_env_names_missing_variables_only():
    with pytest.raises(ValueError) as caught:
        LmsClient.from_env({"EVO_LMS_BASE_URL": "https://lms.example.com", "EVO_LMS_CLIENT_ID": "x"})
    assert ENV_CLIENT_SECRET in str(caught.value)
    with pytest.raises(ValueError) as caught:
        LmsClient.from_env({
            "EVO_LMS_BASE_URL": "https://lms.example.com",
            "EVO_LMS_CLIENT_ID": "x",
            "EVO_LMS_CLIENT_SECRET": "evo_ass_top-secret",
            "EVO_LMS_MAX_RETRIES": "many",
        })
    assert "evo_ass_top-secret" not in str(caught.value)


def test_base_url_with_credentials_is_refused():
    with pytest.raises(ValueError):
        LmsClient("https://user:pw@lms.example.com", "a", "b")


def test_secret_and_token_never_logged(fake, client, caplog):
    caplog.set_level(logging.DEBUG)
    client.get_context(ACTIVITY_ID, SESSION_ID)
    fake.revoked_tokens.add("fake-access-token-1")
    fake.fail_next("activity_progress", "upstream_unavailable")
    _progress(client)
    fake.fail_next("activity_progress", "learner_not_in_session")
    with pytest.raises(LmsApiError) as caught:
        _progress(client)
    wrong = LmsClient(fake.url, fake.client_id, "evo_ass_other-secret", sleep=lambda s: None)
    with pytest.raises(LmsApiError) as refused:
        wrong.get_context(ACTIVITY_ID, SESSION_ID)

    seen = caplog.text + repr(client) + str(caught.value) + repr(wrong) + str(refused.value)
    assert "retry 1" in caplog.text  # the retry is logged, without the secrets
    for secret in (fake.client_secret, "evo_ass_other-secret", *fake.issued_tokens):
        assert secret not in seen

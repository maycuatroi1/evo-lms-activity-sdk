"""examples/quiz runs against examples/dev-lms the way the quickstart says.

The quiz is checked with ``evo-activity check``, then served by ``ActivityService`` with an
``LmsClient`` pointed at the dev LMS over real HTTP: launch with a ticket the dev LMS minted,
save, submit, and the score lands in the dev LMS. The dev LMS's answers are held to the fields of
contract v1.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from evo_lms_activity_sdk import LmsApiError, LmsClient
from evo_lms_activity_sdk.manifest import load_manifest
from evo_lms_activity_sdk.service import ActivityService

ROOT = Path(__file__).resolve().parents[2]
QUIZ = ROOT / "examples" / "quiz"
DEV_LMS = ROOT / "examples" / "dev-lms" / "dev_lms.py"

pytestmark = pytest.mark.skipif(not QUIZ.is_dir(), reason="examples/ is not in this checkout")


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def dev_lms_module():
    return _load("dev_lms", DEV_LMS)


@pytest.fixture(scope="module")
def quiz_module():
    return _load("quiz_activity", QUIZ / "activity.py")


@pytest.fixture
def dev(tmp_path, dev_lms_module):
    bundle = tmp_path / "dist"
    bundle.mkdir()
    shutil.copy(QUIZ / "manifest.json", bundle / "manifest.json")
    (bundle / "index.html").write_text("<!doctype html><title>quiz</title>", encoding="utf-8")
    lms, api, files = dev_lms_module.start(bundle, port=0)
    lms.url = f"http://127.0.0.1:{api.server_address[1]}"
    yield lms
    for server in (api, files):
        server.shutdown()
        server.server_close()


@pytest.fixture
def service(dev, dev_lms_module, quiz_module):
    client = LmsClient(dev.url, dev_lms_module.DEV_CLIENT_ID, dev_lms_module.DEV_CLIENT_SECRET, max_retries=0)
    return ActivityService(quiz_module.Quiz(), client, load_manifest(QUIZ / "manifest.json"))


def call(service, method, path, body=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    status, data, _ = service.handle(method, path, headers, json.dumps(body).encode() if body is not None else b"")
    return status, data


def test_evo_activity_check_passes_on_the_quiz():
    cli = shutil.which("evo-activity", path=os.path.dirname(sys.executable)) or shutil.which("evo-activity")
    assert cli, "evo-activity is not installed"
    done = subprocess.run([cli, "check"], cwd=QUIZ, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert "OK: manifest.json (school_quiz 0.1.0)" in done.stdout


def test_quiz_launch_save_submit_against_the_dev_lms(service, dev):
    ticket = dev.launch()["launch_token"]
    status, launched = call(service, "POST", "/launch", {"launch_token": ticket})
    assert status == 200, launched
    questions = launched["state"]["questions"]
    assert len(questions) == 3
    assert all("answer" not in q for q in questions), "the answer key must stay in the service"
    token = launched["session_token"]

    status, saved = call(service, "PUT", "/state", {"state": {"answers": [1, None, None]}, "progress": 33}, token)
    assert status == 200, saved

    submission_id = str(uuid.uuid4())
    partial = {"submission_id": submission_id, "payload": {"answers": [1, None, None]}}
    status, result = call(service, "POST", "/submit", partial, token)
    assert status == 200, result
    assert result["progress"] == 33 and result["completed"] is False and "score" not in result

    final = {"submission_id": str(uuid.uuid4()), "payload": {"answers": [1, 0, 0]}}
    status, result = call(service, "POST", "/submit", final, token)
    assert status == 200, result
    assert result["completed"] is True
    assert result["score"] == "6.66" and result["feedback"] == "2/3 câu đúng"

    records = dev.records()
    assert [p["progress"] for p in records["progress"]] == [33, 100]
    assert [s["score"] for s in records["scores"]] == ["6.66"]

    # The ticket is single use.
    status, again = call(service, "POST", "/launch", {"launch_token": ticket})
    assert again["code"] == "launch_token_consumed"


def test_quiz_uses_the_instructors_questions(service, dev):
    dev.config = {"questions": [{"prompt": "1 + 1", "choices": ["1", "2"], "answer": 1}], "show_feedback": False}
    _, launched = call(service, "POST", "/launch", {"launch_token": dev.launch()["launch_token"]})
    assert launched["state"]["questions"] == [{"prompt": "1 + 1", "choices": ["1", "2"]}]
    body = {"submission_id": str(uuid.uuid4()), "payload": {"answers": [1]}}
    _, result = call(service, "POST", "/submit", body, launched["session_token"])
    assert result["score"] == "10.00" and "feedback" not in result


@pytest.mark.parametrize("answers", [[0, 0], [0, 0, 7], [0, "a", 0], [True, 0, 0]])
def test_quiz_refuses_a_bad_payload(service, dev, answers):
    _, launched = call(service, "POST", "/launch", {"launch_token": dev.launch()["launch_token"]})
    body = {"submission_id": str(uuid.uuid4()), "payload": {"answers": answers}}
    status, result = call(service, "POST", "/submit", body, launched["session_token"])
    assert (status, result["code"]) == (400, "invalid_request")


def test_read_only_launch_refuses_writes(service, dev):
    _, launched = call(service, "POST", "/launch", {"launch_token": dev.launch(read_only=True)["launch_token"]})
    assert launched["context"]["read_only"] is True
    body = {"submission_id": str(uuid.uuid4()), "payload": {"answers": [0, 0, 0]}}
    status, result = call(service, "POST", "/submit", body, launched["session_token"])
    assert result["code"] == "package_version_revoked"


def test_dev_lms_answers_hold_the_contract_fields(dev, dev_lms_module, contract):
    endpoints = {e["id"]: e for e in contract["endpoints"]}
    issued = dev.launch()
    assert sorted(issued) == sorted(endpoints["launch_session_issue"]["response"]["fields"])
    client = LmsClient(dev.url, dev_lms_module.DEV_CLIENT_ID, dev_lms_module.DEV_CLIENT_SECRET, max_retries=0)
    context = client.verify_launch_data(issued["launch_token"])
    response = endpoints["launch_session_verify"]["response"]
    assert sorted(context) == sorted(response["fields"])
    for part, fields in endpoints["activity_context"]["response"]["nested"].items():
        assert sorted(context[part]) == sorted(fields), part
    for code in dev_lms_module.STATUS:
        assert dev_lms_module.STATUS[code] == contract["error_codes"][code]


def test_dev_lms_refuses_a_wrong_credential(dev):
    client = LmsClient(dev.url, "dev-client", "not-the-dev-secret", max_retries=0)
    with pytest.raises(LmsApiError) as raised:
        client.verify_launch_data(dev.launch()["launch_token"])
    assert raised.value.code == "invalid_credential"


@pytest.mark.parametrize(
    ("path", "fields"),
    [
        ("progress", {"launch_session_id": ["x"], "progress": 10}),
        ("score", {"score": "NaN"}),
        ("score", {"score": "Infinity"}),
    ],
)
def test_dev_lms_answers_a_malformed_write_with_invalid_request(dev, dev_lms_module, path, fields):
    client = LmsClient(dev.url, dev_lms_module.DEV_CLIENT_ID, dev_lms_module.DEV_CLIENT_SECRET, max_retries=0)
    context = client.verify_launch_data(dev.launch()["launch_token"])
    body = {
        "launch_session_id": context["launch_session_id"],
        "learner_id": dev.learner_id,
        "submission_id": str(uuid.uuid4()),
        **fields,
    }
    if path == "progress":
        del body["submission_id"]
    headers = {"authorization": f"Bearer {client._access_token()}"}
    status, data = dev.api("PUT", f"/api/activity-sdk/v1/activities/{dev.activity_id}/{path}", headers, json.dumps(body).encode())
    assert (status, data["code"]) == (400, "invalid_request")

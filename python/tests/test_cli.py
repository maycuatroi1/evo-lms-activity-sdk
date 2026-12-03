"""``evo-activity``: the verify of plan step 27, end to end.

From an empty directory: ``evo-activity init demo && cd demo && evo-activity serve``, then curl
``POST /launch``, ``PUT /state`` and ``POST /submit``. The LMS is the fake built from the contract.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fake_lms import FakeLms, serve

from evo_lms_activity_sdk.cli import main, type_key_from_name
from evo_lms_activity_sdk.manifest import load_manifest

BIN = Path(sys.executable).parent
SERVING = re.compile(r"serving \S+ \S+ on (http://\S+)")


def cli_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("EVO_LMS_", "EVO_ACTIVITY_"))}
    env["PATH"] = f"{BIN}{os.pathsep}{env.get('PATH', '')}"
    env.update(extra)
    return env


@pytest.fixture
def fake(contract):
    lms = FakeLms(contract)
    server, url = serve(lms)
    lms.url = url
    yield lms
    server.shutdown()
    server.server_close()
    assert not lms.unmatched, lms.unmatched


@pytest.fixture
def cli() -> str:
    if shutil.which("evo-activity", path=cli_env()["PATH"]) is None:
        pytest.skip("evo-activity is not installed (pip install -e .)")
    return "evo-activity"


def curl(method: str, url: str, body: dict | None = None, token: str | None = None) -> tuple[int, dict]:
    args = ["curl", "-sS", "-X", method, "-H", "Content-Type: application/json", "-w", "\n%{http_code}"]
    if token:
        args += ["-H", f"Authorization: Bearer {token}"]
    if body is not None:
        args += ["--data", json.dumps(body)]
    out = subprocess.run([*args, url], capture_output=True, text=True, timeout=30, check=True).stdout
    text, _, status = out.rpartition("\n")
    return int(status), json.loads(text)


def test_init_demo_then_serve_answers_the_three_routes(tmp_path, fake, cli):
    if shutil.which("curl") is None:
        pytest.skip("curl is not installed")
    env = cli_env(
        EVO_LMS_BASE_URL=fake.url,
        EVO_LMS_CLIENT_ID=fake.client_id,
        EVO_LMS_CLIENT_SECRET=fake.client_secret,
        EVO_ACTIVITY_PORT="0",
    )
    proc = subprocess.Popen(
        ["bash", "-c", "evo-activity init demo && cd demo && exec evo-activity serve"],
        cwd=tmp_path,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    output: list[str] = []
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            output.append(line)
            found = SERVING.search(line)
            if found:
                base = found.group(1)
                break
        else:
            pytest.fail("serve did not start:\n" + "".join(output))

        status, launched = curl("POST", f"{base}/launch", {"launch_token": "elt1.demo-ticket"})
        assert status == 200, launched
        assert launched["context"]["launch_session_id"] == fake.context["launch_session_id"]
        assert launched["state"] == {"questions": 5, "answered": 0, "correct": 0}
        token = launched["session_token"]

        status, saved = curl("PUT", f"{base}/state", {"state": {"answered": 2}, "progress": 40}, token)
        assert (status, saved) == (200, {"saved": True, "progress": 40})

        submission = {"submission_id": str(uuid.uuid4()), "payload": {"answered": 5, "correct": 4}}
        status, result = curl("POST", f"{base}/submit", submission, token)
        assert status == 200, result
        assert result["progress"] == 100 and result["completed"] is True
        assert result["score"] == "8.00" and result["feedback"] == "4/5 câu đúng"
        assert json.loads(fake.calls("activity_score")[0].body)["score"] == "8.00"

        status, refused = curl("POST", f"{base}/submit", submission)
        assert (status, refused["code"]) == (401, "invalid_credential")
    finally:
        proc.terminate()
        rest, _ = proc.communicate(timeout=10)
    log = "".join(output) + rest
    for secret in (fake.client_secret, token, "elt1.demo-ticket", *fake.issued_tokens):
        assert secret not in log


def test_init_writes_a_project_whose_manifest_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["init", "My Quiz"]) == 0
    project = tmp_path / "My Quiz"
    names = {p.name for p in project.iterdir()}
    assert {"activity.py", "manifest.json", "Dockerfile", ".dockerignore", ".env.example"} <= names
    assert load_manifest(project / "manifest.json")["type_key"] == "my_quiz"
    assert ".env" in (project / ".dockerignore").read_text().split()
    monkeypatch.chdir(project)
    monkeypatch.syspath_prepend(str(project))
    assert main(["check"]) == 0
    assert "OK: manifest.json (my_quiz 0.1.0)" in capsys.readouterr().out


def test_init_refuses_a_directory_in_use(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "keep.txt").write_text("x")
    assert main(["init", "demo"]) == 2
    assert "already exists" in capsys.readouterr().err
    assert main(["init", "x", "--type-key", "Bad-Key"]) == 2


@pytest.mark.parametrize(
    ("name", "key"),
    [("demo", "demo"), ("My-Quiz 2", "my_quiz_2"), ("2048", "activity_2048"), ("a" * 30, "a" * 20)],
)
def test_type_key_from_name(name, key):
    assert type_key_from_name(name) == key


def test_serve_stops_on_a_broken_manifest(tmp_path, cli):
    env = cli_env(
        EVO_LMS_BASE_URL="https://lms.example.com",
        EVO_LMS_CLIENT_ID="id",
        EVO_LMS_CLIENT_SECRET="never-printed",
    )
    subprocess.run([cli, "init", "demo"], cwd=tmp_path, env=env, check=True, capture_output=True)
    manifest_path = tmp_path / "demo" / "manifest.json"
    data = json.loads(manifest_path.read_text())
    data.update(version="v1", client_secret="x")
    manifest_path.write_text(json.dumps(data))
    done = subprocess.run(
        [cli, "serve"], cwd=tmp_path / "demo", env=env, capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 2
    assert "manifest.json is not a valid manifest (invalid_manifest)" in done.stderr
    assert "version must be semver" in done.stderr
    assert "client_secret must not be in the manifest" in done.stderr
    assert "never-printed" not in done.stderr + done.stdout


def test_serve_stops_when_manifest_and_class_disagree(tmp_path, cli):
    subprocess.run([cli, "init", "demo"], cwd=tmp_path, env=cli_env(), check=True, capture_output=True)
    manifest_path = tmp_path / "demo" / "manifest.json"
    data = json.loads(manifest_path.read_text())
    data["config_schema"]["properties"]["questions"]["maximum"] = 50
    manifest_path.write_text(json.dumps(data))
    done = subprocess.run(
        [cli, "serve"], cwd=tmp_path / "demo", env=cli_env(), capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 2
    assert "config_schema differs from Activity.config_schema()" in done.stderr


def test_serve_names_missing_lms_settings(tmp_path, cli):
    subprocess.run([cli, "init", "demo"], cwd=tmp_path, env=cli_env(), check=True, capture_output=True)
    done = subprocess.run(
        [cli, "serve"], cwd=tmp_path / "demo", env=cli_env(), capture_output=True, text=True, timeout=30
    )
    assert done.returncode == 2
    assert "EVO_LMS_BASE_URL, EVO_LMS_CLIENT_ID, EVO_LMS_CLIENT_SECRET" in done.stderr

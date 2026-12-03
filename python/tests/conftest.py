from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

CONTRACT_PATH = Path(__file__).resolve().parents[2] / "contracts" / "activity-sdk.contract.json"


@pytest.fixture(scope="session")
def contract() -> dict[str, Any]:
    if not CONTRACT_PATH.is_file():
        pytest.skip("contracts/activity-sdk.contract.json is not in this checkout")
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def context_dict(**overrides: Any) -> dict[str, Any]:
    """A body of ActivityContextOut as the LMS sends it."""
    activity = {
        "id": "8a3c1e52-55b4-4a52-9b2c-0d7f3a1e9f10",
        "type_key": "flashcard",
        "package_version": "1.2.0",
        "title": "Từ vựng bài 3",
        "config": {"cards": 10},
        "is_graded": True,
        "max_score": "10.00",
    }
    activity.update(overrides.pop("activity", {}))
    data = {
        "launch_session_id": "0f5d7c1a-7c39-4a7e-8f8e-2b1a0c9d4e11",
        "read_only": False,
        "activity": activity,
        "learner": {"id": "b8e0c6f4-1d2a-4f6b-9a3e-5c7d8e9f0a12", "display_name": "Nguyễn Văn A"},
        "course_class": {"id": "c1d2e3f4-a5b6-4c7d-8e9f-0a1b2c3d4e13", "code": "ENG101-01"},
        "attempt": {"index": 1, "remaining": 2, "deadline_at": "2026-12-31T23:59:00Z"},
    }
    data.update(overrides)
    return data

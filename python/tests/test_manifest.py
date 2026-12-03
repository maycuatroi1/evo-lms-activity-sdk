"""manifest.json checks against the ``manifest`` section of contract v1."""

from __future__ import annotations

import json
from typing import Any

import pytest

from evo_lms_activity_sdk import ManifestError, load_manifest, validate_manifest
from evo_lms_activity_sdk.manifest import (
    FORBIDDEN_FIELDS,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    check_activity_matches,
)
from test_activity import Flashcards


def manifest(**overrides: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "contract_version": "1",
        "type_key": "flashcard",
        "version": "1.2.0",
        "label_vi": "Thẻ ghi nhớ",
        "label_en": "Flashcards",
        "config_schema": Flashcards().config_schema(),
        "payload_schema": {"type": "object"},
        "supports_progress": True,
        "supports_score": True,
        "max_score": "10.00",
        "service_base_url": "https://activity.example.com",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not _DROP}


_DROP = object()


def problems(data: Any) -> list[str]:
    with pytest.raises(ManifestError) as caught:
        validate_manifest(data)
    return caught.value.problems


def test_field_lists_follow_the_contract(contract):
    section = contract["manifest"]
    assert list(REQUIRED_FIELDS) == section["required"]
    assert list(OPTIONAL_FIELDS) == section["optional"]
    assert list(FORBIDDEN_FIELDS) == section["forbidden"]


def test_valid_manifest_passes():
    assert validate_manifest(manifest())["type_key"] == "flashcard"


def test_null_optional_fields_count_as_absent():
    validate_manifest(manifest(supports_score=False, max_score=None, webhook_url=None))


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        ({"contract_version": 1}, 'contract_version must be the string "1"'),
        ({"version": "1.0"}, "version must be semver"),
        ({"label_vi": "   "}, "label_vi must be a non-empty string"),
        ({"label_en": "x" * 256}, "label_en is longer than 255"),
        ({"config_schema": []}, "config_schema must be a JSON Schema object"),
        ({"payload_schema": {"$schema": "http://json-schema.org/draft-07/schema#"}}, "Draft 2020-12"),
        ({"supports_progress": "yes"}, "supports_progress must be true or false"),
        ({"max_score": _DROP}, "max_score is required when supports_score is true"),
        ({"supports_score": False}, "max_score must be left out"),
        ({"max_score": "0"}, "max_score must be a positive number"),
        ({"max_score": "10.123"}, "more than 2 decimal places"),
        ({"max_score": 123456}, "more than 7 digits"),
        ({"service_base_url": "http://activity.example.com"}, "service_base_url must be a full https URL"),
        ({"webhook_url": "https://user:pw@activity.example.com/hook"}, "user:password@"),
        ({"frontend_entry": "../index.html"}, "frontend_entry must not hold an empty or .. segment"),
        ({"frontend_entry": "a%2e%2e/index.html"}, "frontend_entry must be a relative POSIX path"),
        ({"client_secret": "x"}, "client_secret must not be in the manifest"),
        ({"extra": 1}, "unknown field extra"),
        ({"service_base_url": _DROP}, "service_base_url is required"),
    ],
)
def test_broken_rule_is_named(overrides, expected):
    found = problems(manifest(**overrides))
    assert any(expected in p for p in found), found


def test_every_problem_is_listed_at_once():
    found = problems(manifest(version="x", label_en="", max_score="-1"))
    assert len(found) == 3


@pytest.mark.parametrize("type_key", ["Flashcard", "1card", "a" * 21, "card-game"])
def test_type_key_alone_answers_type_key_invalid(type_key):
    with pytest.raises(ManifestError) as caught:
        validate_manifest(manifest(type_key=type_key))
    assert caught.value.code == "type_key_invalid"
    assert caught.value.status == 422


def test_type_key_with_other_problems_answers_invalid_manifest():
    with pytest.raises(ManifestError) as caught:
        validate_manifest(manifest(type_key="Bad", version="x"))
    assert caught.value.code == "invalid_manifest"


def test_load_manifest_names_the_file(tmp_path):
    path = tmp_path / "manifest.json"
    with pytest.raises(ManifestError, match="file not found"):
        load_manifest(path)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ManifestError, match="not valid JSON") as caught:
        load_manifest(path)
    assert str(path) in str(caught.value)
    path.write_text(json.dumps(manifest()), encoding="utf-8")
    assert load_manifest(path)["version"] == "1.2.0"


def test_manifest_must_match_the_class():
    check_activity_matches(manifest(), Flashcards())
    with pytest.raises(ManifestError) as caught:
        check_activity_matches(
            manifest(supports_score=False, config_schema={"type": "object"}), Flashcards()
        )
    assert len(caught.value.problems) == 2
    assert "supports_score is false but Flashcards.supports_score is true" in caught.value.problems[0]

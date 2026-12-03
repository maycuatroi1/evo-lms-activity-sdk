"""``manifest.json`` of an activity package, checked against contract v1.

The rules are the ``manifest`` section of contracts/activity-sdk.contract.json: required,
optional and forbidden fields, ``type_key``, semver ``version``, labels, JSON Schemas, score and
URL rules. ``evo-activity serve`` checks the manifest before it listens, and also checks that it
agrees with the ``AbstractActivity`` subclass it serves, so a package the LMS would refuse never
starts. The LMS checks the same manifest again when the package is uploaded; what needs the LMS
(reserved type keys, a version above every earlier one, DNS of the URLs) is left to it.
"""

from __future__ import annotations

import json
import re
import urllib.parse
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from .activity import JSON_SCHEMA_DIALECT, AbstractActivity
from .errors import ContractError

MANIFEST_FILE = "manifest.json"
MANIFEST_CONTRACT_VERSION = "1"

REQUIRED_FIELDS: tuple[str, ...] = (
    "contract_version",
    "type_key",
    "version",
    "label_vi",
    "label_en",
    "config_schema",
    "payload_schema",
    "supports_progress",
    "supports_score",
    "service_base_url",
)
OPTIONAL_FIELDS: tuple[str, ...] = (
    "max_score",
    "webhook_url",
    "frontend_entry",
    "frontend_remote_url",
)
FORBIDDEN_FIELDS: tuple[str, ...] = (
    "owner_university_id",
    "university_id",
    "client_secret",
    "private_key",
    "webhook_secret",
)
URL_FIELDS: tuple[str, ...] = ("service_base_url", "webhook_url", "frontend_remote_url")

TYPE_KEY_MAX_LENGTH = 20
TYPE_KEY_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
VERSION_PATTERN = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(-[0-9A-Za-z.-]+)?$")
LABEL_MAX_LENGTH = 255
FRONTEND_ENTRY_MAX_LENGTH = 255
MAX_SCORE_DIGITS = 7
MAX_SCORE_DECIMAL_PLACES = 2


class ManifestError(ContractError):
    """The manifest breaks contract v1. ``problems`` lists every rule broken, one line each."""

    def __init__(self, code: str, problems: list[str], path: str | Path | None = None) -> None:
        self.problems = list(problems)
        self.path = None if path is None else str(path)
        where = f"{self.path}: " if self.path else ""
        super().__init__(code, where + "; ".join(self.problems))


def load_manifest(path: str | Path) -> dict[str, Any]:
    """Read and check ``manifest.json``; raise ``ManifestError`` naming every broken rule."""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ManifestError("invalid_manifest", ["file not found"], path) from None
    except OSError as exc:
        raise ManifestError("invalid_manifest", [f"cannot read: {exc.strerror}"], path) from None
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ManifestError("invalid_manifest", [f"not valid JSON: {exc}"], path) from None
    try:
        return validate_manifest(data)
    except ManifestError as exc:
        raise ManifestError(exc.code, exc.problems, path) from None


def validate_manifest(data: Any) -> dict[str, Any]:
    """Check a manifest object against contract v1 and return it as a dict.

    The code is ``type_key_invalid`` when the type key is the only problem, else
    ``invalid_manifest``, the code the LMS answers for the same manifest.
    """
    if not isinstance(data, Mapping):
        raise ManifestError("invalid_manifest", ["the manifest must be a JSON object"])
    # An optional field set to null counts as left out, as in the LMS.
    data = {k: v for k, v in data.items() if not (k in OPTIONAL_FIELDS and v is None)}
    problems: list[str] = []
    type_key_problems: list[str] = []

    for name in FORBIDDEN_FIELDS:
        if name in data:
            problems.append(f"{name} must not be in the manifest (no credential or tenant field)")
    known = set(REQUIRED_FIELDS) | set(OPTIONAL_FIELDS) | set(FORBIDDEN_FIELDS)
    for name in sorted(set(data) - known):
        problems.append(f"unknown field {name}")
    for name in REQUIRED_FIELDS:
        if name not in data:
            problems.append(f"{name} is required")

    if "contract_version" in data and data["contract_version"] != MANIFEST_CONTRACT_VERSION:
        problems.append(f'contract_version must be the string "{MANIFEST_CONTRACT_VERSION}"')

    if "type_key" in data:
        type_key = data["type_key"]
        if not isinstance(type_key, str) or not TYPE_KEY_PATTERN.match(type_key):
            type_key_problems.append(
                "type_key must start with a-z and hold only a-z, 0-9 and _"
            )
        elif len(type_key) > TYPE_KEY_MAX_LENGTH:
            type_key_problems.append(f"type_key is longer than {TYPE_KEY_MAX_LENGTH} characters")

    if "version" in data:
        version = data["version"]
        if not isinstance(version, str) or not VERSION_PATTERN.match(version):
            problems.append("version must be semver MAJOR.MINOR.PATCH[-PRERELEASE]")

    for name in ("label_vi", "label_en"):
        if name in data:
            label = data[name]
            if not isinstance(label, str) or not label.strip():
                problems.append(f"{name} must be a non-empty string")
            elif len(label.strip()) > LABEL_MAX_LENGTH:
                problems.append(f"{name} is longer than {LABEL_MAX_LENGTH} characters")

    for name in ("config_schema", "payload_schema"):
        if name in data:
            problems.extend(_schema_problems(name, data[name]))

    for name in ("supports_progress", "supports_score"):
        if name in data and not isinstance(data[name], bool):
            problems.append(f"{name} must be true or false")

    supports_score = data.get("supports_score")
    if supports_score is True and "max_score" not in data:
        problems.append("max_score is required when supports_score is true")
    if supports_score is False and "max_score" in data:
        problems.append("max_score must be left out when supports_score is false")
    if "max_score" in data:
        problems.extend(_max_score_problems(data["max_score"]))

    for name in URL_FIELDS:
        if name in data:
            problems.extend(_url_problems(name, data[name]))

    if "frontend_entry" in data:
        problems.extend(_frontend_entry_problems(data["frontend_entry"]))

    if problems or type_key_problems:
        code = "type_key_invalid" if type_key_problems and not problems else "invalid_manifest"
        raise ManifestError(code, type_key_problems + problems)
    return dict(data)


def check_activity_matches(manifest: Mapping[str, Any], activity: AbstractActivity) -> None:
    """Check the manifest says what the ``AbstractActivity`` subclass does.

    ``supports_score`` must match the class attribute, and ``config_schema`` must be the schema
    ``config_schema()`` returns: the LMS shows the teacher the manifest's form and hands the
    filled values to the class.
    """
    problems: list[str] = []
    cls = type(activity).__qualname__
    if manifest.get("supports_score") is not type(activity).supports_score:
        problems.append(
            f"supports_score is {json.dumps(manifest.get('supports_score'))} but "
            f"{cls}.supports_score is {json.dumps(type(activity).supports_score)}"
        )
    schema = activity.describe_config()
    if _without_dialect(manifest.get("config_schema")) != _without_dialect(schema):
        problems.append(
            f"config_schema differs from {cls}.config_schema(); "
            "run `evo-activity config-schema` to print the one the class returns"
        )
    if problems:
        raise ManifestError("invalid_manifest", problems)


def _without_dialect(schema: Any) -> Any:
    # "$schema" left out means Draft 2020-12 on both sides.
    if isinstance(schema, Mapping):
        return {k: v for k, v in schema.items() if not (k == "$schema" and v == JSON_SCHEMA_DIALECT)}
    return schema


def _schema_problems(name: str, schema: Any) -> list[str]:
    if not isinstance(schema, Mapping):
        return [f"{name} must be a JSON Schema object"]
    dialect = schema.get("$schema", JSON_SCHEMA_DIALECT)
    if dialect != JSON_SCHEMA_DIALECT:
        return [f"{name} must use JSON Schema Draft 2020-12 ($schema {JSON_SCHEMA_DIALECT})"]
    if schema.get("type", "object") != "object":
        return [f"{name} must describe an object"]
    return []


def _max_score_problems(value: Any) -> list[str]:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return ["max_score must be a number"]
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return ["max_score must be a number"]
    if not number.is_finite() or number <= 0:
        return ["max_score must be a positive number"]
    exponent = number.as_tuple().exponent
    places = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    if places > MAX_SCORE_DECIMAL_PLACES:
        return [f"max_score has more than {MAX_SCORE_DECIMAL_PLACES} decimal places"]
    integer_digits = len(str(int(number))) if number >= 1 else 0
    if integer_digits + MAX_SCORE_DECIMAL_PLACES > MAX_SCORE_DIGITS:
        return [f"max_score has more than {MAX_SCORE_DIGITS} digits"]
    return []


def _url_problems(name: str, value: Any) -> list[str]:
    if not isinstance(value, str):
        return [f"{name} must be a string"]
    parts = urllib.parse.urlsplit(value)
    if parts.scheme != "https" or not parts.hostname:
        return [f"{name} must be a full https URL"]
    if parts.username is not None or parts.password is not None:
        return [f"{name} must not carry user:password@"]
    return []


def _frontend_entry_problems(value: Any) -> list[str]:
    if not isinstance(value, str) or not value:
        return ["frontend_entry must be a non-empty string"]
    if len(value) > FRONTEND_ENTRY_MAX_LENGTH:
        return [f"frontend_entry is longer than {FRONTEND_ENTRY_MAX_LENGTH} characters"]
    if value.startswith("/") or any(c in value for c in ':\\%?#'):
        return ["frontend_entry must be a relative POSIX path without :, \\, %, ? or #"]
    if any(segment in ("", "..") for segment in value.split("/")):
        return ["frontend_entry must not hold an empty or .. segment"]
    return []

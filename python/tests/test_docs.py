"""docs/error-codes.md lists exactly the error codes of the contract and of the JS SDK."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DOC = ROOT / "docs" / "error-codes.md"
JS_ERRORS = ROOT / "js" / "src" / "errors.js"
ROW = re.compile(r"^\| `([a-z_]+)` \|(?: (\d{3}) \|)?")


def _rows(section: str) -> list[tuple[str, str | None]]:
    if not DOC.is_file():
        pytest.skip("docs/ is not in this checkout")
    text = DOC.read_text(encoding="utf-8")
    body = text.split(f"## {section}\n", 1)[1].split("\n## ", 1)[0]
    return [(m.group(1), m.group(2)) for line in body.splitlines() if (m := ROW.match(line))]


def test_contract_table_matches_the_contract(contract):
    rows = _rows("Contract v1 codes")
    codes = [code for code, _ in rows]
    assert len(codes) == len(set(codes)), "a code is listed twice"
    assert {code: int(status) for code, status in rows} == contract["error_codes"]


def test_browser_table_matches_the_js_sdk():
    if not JS_ERRORS.is_file():
        pytest.skip("js/ is not in this checkout")
    source = JS_ERRORS.read_text(encoding="utf-8")
    block = source.split("LOCAL_ERROR_CODES = Object.freeze([", 1)[1].split("]", 1)[0]
    local = re.findall(r'"([a-z_]+)"', block)
    assert [code for code, _ in _rows("Codes of the browser only")] == local


def test_quickstart_links_resolve():
    quickstart = ROOT / "docs" / "quickstart.md"
    if not quickstart.is_file():
        pytest.skip("docs/ is not in this checkout")
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", quickstart.read_text(encoding="utf-8")):
        if target.startswith(("http://", "https://")):
            continue
        assert (quickstart.parent / target).exists(), target


def test_example_manifest_has_no_secret():
    text = (ROOT / "examples" / "quiz" / "manifest.json").read_text(encoding="utf-8")
    manifest = json.loads(text)
    assert not {"client_secret", "private_key", "webhook_secret"} & manifest.keys()

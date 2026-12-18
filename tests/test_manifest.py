"""Tests for frozen 24-prompt manifest integrity and SHA-256 verification."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from runner.manifest import ManifestVerificationError, load_and_verify_suite

PROMPTS_PATH = Path(__file__).resolve().parents[1] / "prompts" / "v1.json"


def test_v1_manifest_valid_and_24_prompts() -> None:
    suite = load_and_verify_suite(PROMPTS_PATH)
    assert suite.suite_version == "v1"
    assert suite.protocol_version == "v1"
    assert len(suite.prompts) == 24
    assert len(suite.bundle_sha256) == 64

    counts = Counter(p.category for p in suite.prompts)
    assert counts["reasoning"] == 4
    assert counts["code"] == 4
    assert counts["json_extraction"] == 4
    assert counts["classification"] == 3
    assert counts["math"] == 4
    assert counts["multilingual_vi"] == 1
    assert counts["multilingual_ja"] == 1
    assert counts["multilingual_fr"] == 1
    assert counts["format_constrained"] == 1
    assert counts["open_ended"] == 1

    f2 = next(p for p in suite.prompts if p.id == "F2")
    assert f2.exclude_from_answer_match is True
    assert sum(1 for p in suite.prompts if not p.exclude_from_answer_match) == 23


def test_tampered_prompt_fails_closed(tmp_path: Path) -> None:
    data = json.loads(PROMPTS_PATH.read_text(encoding="utf-8"))
    data["prompts"][0]["prompt"] += " extra"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ManifestVerificationError, match="SHA-256 mismatch"):
        load_and_verify_suite(bad)


def test_tampered_bundle_hash_fails_closed(tmp_path: Path) -> None:
    data = json.loads(PROMPTS_PATH.read_text(encoding="utf-8"))
    data["bundle_sha256"] = "0" * 64
    bad = tmp_path / "bad_bundle.json"
    bad.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(ManifestVerificationError, match="Bundle SHA-256 mismatch"):
        load_and_verify_suite(bad)

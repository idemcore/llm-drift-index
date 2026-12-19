"""Tests for the public black-box receipt summary and same-UTC-day overwrite protection."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

from runner.main import PUBLIC_RECEIPT_STORAGE, public_receipt_view, run_daily
from runner.receipt import canonical_json, verify_receipt_offline

ROOT = Path(__file__).resolve().parents[1]
PROMPTS_PATH = ROOT / "prompts" / "v1.json"
VECTORS = ROOT / "tests" / "fixtures" / "vectors_r2.json"

_ALLOWED = {
    "storage",
    "receipt_version",
    "receipt_id",
    "issued_at",
    "model_id",
    "privacy",
    "output_text_hash",
    "key_id",
    "receipt_sha256",
}


def _vector_receipt() -> dict:
    v = json.loads(VECTORS.read_text(encoding="utf-8"))
    if isinstance(v, list):
        v = v[0]
    if "receipt" not in v and isinstance(v.get("vectors"), list):
        v = v["vectors"][0]
    return copy.deepcopy(v["receipt"])


def test_public_receipt_view_keeps_only_blackbox_fields_and_digest() -> None:
    receipt = _vector_receipt()
    view = public_receipt_view(receipt)
    assert view["storage"] == PUBLIC_RECEIPT_STORAGE
    assert set(view) <= _ALLOWED
    assert "signature" not in view
    assert view["receipt_id"] == receipt["receipt_id"]
    assert view["receipt_sha256"] == hashlib.sha256(canonical_json(receipt)).hexdigest()
    # Idempotent: summarising a summary changes nothing.
    assert public_receipt_view(view) == view


def test_published_daily_files_hold_only_blackbox_receipt_summaries() -> None:
    files = sorted((ROOT / "data" / "daily").glob("*.json"))
    assert files
    for f in files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        for ep in doc["endpoints"].values():
            for rec in ep.get("records", []):
                rcpt = rec.get("receipt")
                if rcpt is None:
                    continue
                assert rcpt.get("storage") == PUBLIC_RECEIPT_STORAGE, f
                assert set(rcpt) <= _ALLOWED, f
                rv = rec.get("receipt_verification") or {}
                assert rv.get("receipt_id") == rcpt.get("receipt_id")


def test_live_rerun_same_utc_day_keeps_existing_file(tmp_path: Path, monkeypatch) -> None:
    for var in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GCP_VERTEX_SA_JSON",
        "IDEMCORE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)
    daily = tmp_path / "daily" / "2026-12-19.json"
    daily.parent.mkdir(parents=True)
    original = json.dumps({"date": "2026-12-19", "dry_run": False, "has_completed_endpoints": True,
                           "endpoints": {}, "marker": "first-run"}) + "\n"
    daily.write_text(original, encoding="utf-8")

    res = run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=False)
    assert res["skipped_existing"] is True
    assert daily.read_text(encoding="utf-8") == original
    assert not (tmp_path / "latest.json").exists()

    res = run_daily(
        prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=False, overwrite=True
    )
    assert not res.get("skipped_existing")
    # No credentials, so nothing completed and no daily file is written at all.
    assert res["has_completed_endpoints"] is False
    assert (tmp_path / "latest.json").exists()


def test_dry_run_is_not_blocked_by_existing_file(tmp_path: Path) -> None:
    run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=True)
    daily = tmp_path / "daily" / "2026-12-19.json"
    daily.write_text("{}\n", encoding="utf-8")
    res = run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=True)
    assert not res.get("skipped_existing")
    assert json.loads(daily.read_text(encoding="utf-8"))["dry_run"] is True


def test_vector_receipt_verifies_before_summary() -> None:
    receipt = _vector_receipt()
    jwk = json.loads(VECTORS.read_text(encoding="utf-8"))["public_jwk"]
    res = verify_receipt_offline(receipt, None, keys={"keys": [jwk]}).to_dict()
    assert res["signature_valid"] is True

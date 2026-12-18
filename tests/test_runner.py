"""End-to-end tests for dry-run mode, missing-key skip behavior, and panel rules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runner.config import default_panel
from runner.main import assert_no_secret_leaks, run_daily

PROMPTS_PATH = Path(__file__).resolve().parents[1] / "prompts" / "v1.json"


def test_panel_has_five_vertex_and_idemcore_endpoints_with_same_weights_pair() -> None:
    panel = default_panel()
    ids = [ep.id for ep in panel]
    providers = [ep.provider.lower() for ep in panel]
    assert all("together" not in p for p in providers)
    assert all("fireworks" not in p for p in providers)
    assert ids == [
        "anthropic",
        "google-gemini-flash",
        "google-gemini-pro",
        "vertex-gpt-oss-120b",
        "idemcore-gpt-oss-120b",
    ]
    pair = [ep for ep in panel if ep.panel_group == "same-weights-pair"]
    assert {ep.id for ep in pair} == {"vertex-gpt-oss-120b", "idemcore-gpt-oss-120b"}
    assert all(ep.weights_family == "gpt-oss-120b" for ep in pair)


def test_missing_keys_skip_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GCP_VERTEX_SA_JSON",
        "FIREWORKS_API_KEY",
        "IDEMCORE_API_KEY",
    ):
        monkeypatch.delenv(var, raising=False)

    res = run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=False)
    assert res["has_completed_endpoints"] is False
    for ep_data in res["daily"]["endpoints"].values():
        assert ep_data["status"] == "skipped_no_key"
    assert res["latest"]["status"] == "awaiting_first_run"
    assert res["latest"]["days_recorded"] == 0
    assert not (tmp_path / "daily" / "2026-12-19.json").exists()


def test_dry_run_end_to_end(tmp_path: Path) -> None:
    res = run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=True)
    assert res["has_completed_endpoints"] is True
    daily_file = tmp_path / "daily" / "2026-12-19.json"
    latest_file = tmp_path / "latest.json"
    assert daily_file.exists()
    assert latest_file.exists()

    latest = json.loads(latest_file.read_text(encoding="utf-8"))
    assert latest["days_recorded"] == 1
    assert latest["prompt_count"] == 24
    by_id = {e["id"]: e for e in latest["endpoints"]}
    assert by_id["idemcore-gpt-oss-120b"]["same_day_bit_match"]["pct"] == 100.0
    assert by_id["idemcore-gpt-oss-120b"]["receipt_verification"]["pct"] == 100.0
    assert by_id["vertex-gpt-oss-120b"]["same_day_bit_match"]["pct"] < 100.0
    assert by_id["vertex-gpt-oss-120b"]["receipt_verification"]["pct"] == 0.0


def test_secret_leak_guard() -> None:
    with pytest.raises(RuntimeError, match="Secret-like"):
        assert_no_secret_leaks("leaked key " + "sk-" + "a" * 24)


def test_dry_run_persists_receipt_json(tmp_path: Path) -> None:
    run_daily(prompts_path=PROMPTS_PATH, data_dir=tmp_path, run_date="2026-12-19", dry_run=True)
    daily = json.loads((tmp_path / "daily" / "2026-12-19.json").read_text(encoding="utf-8"))
    recs = daily["endpoints"]["idemcore-gpt-oss-120b"]["records"]
    assert len(recs) == 120
    assert all(isinstance(r["receipt"], dict) and r["receipt_verification"]["verified"] for r in recs)
    assert all("share_url" in r and "receipt_disclosure" in r for r in recs)
    other = daily["endpoints"]["vertex-gpt-oss-120b"]["records"]
    assert all(r["receipt"] is None for r in other)


def test_secret_guard_ignores_public_signature_text_but_catches_keys() -> None:
    import pytest as _pytest

    sig_like = "sk-" + "B" * 30
    doc = json.dumps({"records": [{"receipt": {"signature": sig_like, "receipt_id": "rcpt_x"}}]})
    assert_no_secret_leaks(doc)
    leak = json.dumps({"records": [{"note": "leaked " + "sk-" + "c" * 24}]})
    with _pytest.raises(RuntimeError, match="Secret-like"):
        assert_no_secret_leaks(leak)

"""End-to-end tests for dry-run mode, missing-key skip behavior, and panel rules."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from runner.config import default_panel
from runner.main import assert_no_secret_leaks, run_daily

PROMPTS_PATH = Path(__file__).resolve().parents[1] / "prompts" / "v1.json"


def test_panel_excludes_together_ai_and_has_fireworks_idemcore_pair() -> None:
    panel = default_panel()
    ids = [ep.id for ep in panel]
    providers = [ep.provider.lower() for ep in panel]
    assert all("together" not in p for p in providers)
    assert "fireworks-gpt-oss-120b" in ids
    assert "idemcore-gpt-oss-120b" in ids
    assert len(panel) == 5


def test_missing_keys_skip_gracefully(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for var in (
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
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
    assert by_id["fireworks-gpt-oss-120b"]["same_day_bit_match"]["pct"] < 100.0
    assert by_id["fireworks-gpt-oss-120b"]["receipt_verification"]["pct"] == 0.0


def test_secret_leak_guard() -> None:
    with pytest.raises(RuntimeError, match="Secret-like"):
        assert_no_secret_leaks("leaked key " + "sk-" + "a" * 24)

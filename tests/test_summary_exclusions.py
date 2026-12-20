"""Rolling summary leaves out listed endpoint-days while raw daily files stay unchanged."""

from __future__ import annotations

import json
from pathlib import Path

from runner.config import SUMMARY_EXCLUDED_ENDPOINT_DAYS, default_panel
from runner.main import build_latest_summary
from runner.manifest import load_and_verify_suite

ROOT = Path(__file__).resolve().parents[1]
PROMPTS_PATH = ROOT / "prompts" / "v1.json"
DATA_DIR = ROOT / "data"


def _load_days() -> list[dict]:
    return [
        json.loads(f.read_text(encoding="utf-8"))
        for f in sorted((DATA_DIR / "daily").glob("*.json"))
    ]


def test_anthropic_config_error_day_is_listed() -> None:
    assert SUMMARY_EXCLUDED_ENDPOINT_DAYS["anthropic"]["2026-12-18"] == (
        "runner_config_error_fixed_in_d5b62bf"
    )
    # The raw daily log for the excluded endpoint-day is retained.
    assert (DATA_DIR / "daily" / "2026-12-18.json").exists()


def test_summary_counts_anthropic_from_first_valid_day() -> None:
    suite = load_and_verify_suite(PROMPTS_PATH)
    days = _load_days()
    summary = build_latest_summary(
        suite=suite, endpoints=default_panel(), daily_runs=days, dry_run=False
    )
    by_id = {e["id"]: e for e in summary["endpoints"]}
    anthropic = by_id["anthropic"]

    counted = [
        d
        for d in days
        if d["date"] != "2026-12-18"
        and d["endpoints"].get("anthropic", {}).get("status") == "completed"
    ]
    expected_den = sum(
        d["endpoints"]["anthropic"]["metrics"]["availability"]["denominator"] for d in counted
    )
    expected_num = sum(
        d["endpoints"]["anthropic"]["metrics"]["availability"]["numerator"] for d in counted
    )
    assert anthropic["availability"]["numerator"] == expected_num
    assert anthropic["availability"]["denominator"] == expected_den
    assert anthropic["baseline_date"] == "2026-12-19"
    assert all(pt["date"] != "2026-12-18" for pt in anthropic["daily_series"])

    assert {
        "endpoint_id": "anthropic",
        "date": "2026-12-18",
        "reason": "runner_config_error_fixed_in_d5b62bf",
    } in summary["summary_exclusions"]

    # Other endpoints keep both recorded days.
    for ep_id, ep in by_id.items():
        if ep_id == "anthropic":
            continue
        recorded = [
            d for d in days if d["endpoints"].get(ep_id, {}).get("status") == "completed"
        ]
        total = sum(
            d["endpoints"][ep_id]["metrics"]["availability"]["denominator"] for d in recorded
        )
        assert ep["availability"]["denominator"] == total

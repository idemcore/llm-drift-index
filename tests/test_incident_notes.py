"""incident_notes are informational: they never change availability or any summary metric."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import runner.main as runner_main
from runner.config import INCIDENT_NOTES, SUMMARY_EXCLUDED_ENDPOINT_DAYS, default_panel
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


def _build(days: list[dict]) -> dict:
    suite = load_and_verify_suite(PROMPTS_PATH)
    return build_latest_summary(
        suite=suite,
        endpoints=default_panel(),
        daily_runs=days,
        dry_run=False,
        updated_at_utc="2026-12-27T00:00:00Z",
    )


def test_incident_note_for_gpt_oss_120b_2026_12_26_is_published() -> None:
    summary = _build(_load_days())
    notes = summary["incident_notes"]
    assert isinstance(notes, list) and notes
    note = next(
        n for n in notes
        if n["endpoint_id"] == "idemcore-gpt-oss-120b" and n["date"] == "2026-12-26"
    )
    assert note["hardware_from"] == "NVIDIA H100"
    assert note["hardware_to"] == "AMD Instinct MI300X"
    assert note["restored_date"] == "2026-12-27"
    assert note["restored_marker"] == "identity_change"
    assert note["catchup_path"] == "data/catchup/2026-12-27-idemcore-gpt-oss-120b.json"
    assert (ROOT / note["catchup_path"]).exists()
    assert note["catchup_merged_into_incident_date"] is False
    assert note["excluded_from_summary"] is False
    assert note["availability_adjusted"] is False
    assert "not merged into 2026-12-26" in note["note_en"]
    assert "không được gộp vào ngày 2026-12-26" in note["note_vi"]


def test_incident_notes_do_not_change_availability_or_any_metric(monkeypatch) -> None:
    days = _load_days()
    with_notes = _build(days)
    monkeypatch.setattr(runner_main, "INCIDENT_NOTES", ())
    without_notes = _build(days)

    assert without_notes["incident_notes"] == []
    assert with_notes["incident_notes"]

    # Everything except the incident_notes array itself is byte-for-byte identical.
    a = {k: v for k, v in with_notes.items() if k != "incident_notes"}
    b = {k: v for k, v in without_notes.items() if k != "incident_notes"}
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)

    for ep_a, ep_b in zip(with_notes["endpoints"], without_notes["endpoints"], strict=True):
        assert ep_a["id"] == ep_b["id"]
        assert ep_a["availability"]["numerator"] == ep_b["availability"]["numerator"]
        assert ep_a["availability"]["denominator"] == ep_b["availability"]["denominator"]
        assert ep_a["availability"] == ep_b["availability"]


def test_incident_day_is_not_a_summary_exclusion_and_stays_counted() -> None:
    days = _load_days()
    summary = _build(days)
    assert "2026-12-26" not in SUMMARY_EXCLUDED_ENDPOINT_DAYS.get("idemcore-gpt-oss-120b", {})
    assert not any(
        x["endpoint_id"] == "idemcore-gpt-oss-120b" and x["date"] == "2026-12-26"
        for x in summary["summary_exclusions"]
    )
    day = next((d for d in days if d["date"] == "2026-12-26"), None)
    if day is None:
        return
    gpt = next(e for e in summary["endpoints"] if e["id"] == "idemcore-gpt-oss-120b")
    assert any(pt["date"] == "2026-12-26" for pt in gpt["daily_series"])
    recorded = [
        d for d in days
        if d["endpoints"].get("idemcore-gpt-oss-120b", {}).get("status") == "completed"
    ]
    expected_num = sum(
        d["endpoints"]["idemcore-gpt-oss-120b"]["metrics"]["availability"]["numerator"] for d in recorded
    )
    expected_den = sum(
        d["endpoints"]["idemcore-gpt-oss-120b"]["metrics"]["availability"]["denominator"] for d in recorded
    )
    assert gpt["availability"]["numerator"] == expected_num
    assert gpt["availability"]["denominator"] == expected_den


def test_incident_notes_constant_is_not_mutated_by_building() -> None:
    before = copy.deepcopy([dict(n) for n in INCIDENT_NOTES])
    summary = _build(_load_days())
    summary["incident_notes"][0]["date"] = "changed"
    assert [dict(n) for n in INCIDENT_NOTES] == before


def test_afternoon_return_to_aws_h100_is_recorded_without_reattributing_2026_12_27() -> None:
    summary = _build(_load_days())
    note = next(
        n for n in summary["incident_notes"]
        if n["endpoint_id"] == "idemcore-gpt-oss-120b" and n["date"] == "2026-12-26"
    )
    assert list(note["hardware_path"]) == ["NVIDIA H100", "AMD Instinct MI300X", "AWS NVIDIA H100"]
    assert note["returned_to"] == "AWS NVIDIA H100"
    assert note["returned_date"] == "2026-12-27"
    assert note["returned_time_of_day"] == "afternoon"
    # The 2026-12-27 daily measurement ran on AMD Instinct MI300X, before the afternoon return.
    assert note["daily_measurement_hardware"]["2026-12-27"] == "AMD Instinct MI300X"
    assert "afternoon of 2026-12-27 (ICT)" in note["note_en"]
    assert "chiều ngày 2026-12-27" in note["note_vi"]
    assert note["excluded_from_summary"] is False
    assert note["availability_adjusted"] is False

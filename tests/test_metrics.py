"""Tests for answer extractors and all 3 drift index metric formulas."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from runner.extractors import UNPARSED, extract_answer
from runner.manifest import load_and_verify_suite
from runner.metrics import (
    compute_day_endpoint_metrics,
    compute_rolling_30d_metrics,
    wilson_ci_95,
)

PROMPTS_PATH = Path(__file__).resolve().parents[1] / "prompts" / "v1.json"


def _rec(
    prompt_id: str,
    rep: int,
    text: str,
    *,
    status: str = "ok",
    verified: bool = False,
    model: str = "m-v1",
    fp: str = "fp-1",
) -> dict[str, Any]:
    return {
        "prompt_id": prompt_id,
        "repetition": rep,
        "status": status,
        "output_text": text,
        "output_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if status == "ok" else None,
        "returned_model": model,
        "system_fingerprint": fp,
        "finish_reason": "stop",
        "receipt_verification": {"verified": verified} if verified else None,
    }


def test_extractors() -> None:
    assert extract_answer("integer", " 5 ") == "5"
    assert extract_answer("integer", "five") == UNPARSED
    assert extract_answer("number", "80.0") == "80"
    assert extract_answer("lowercase_word", "Apples.") == "apples"
    assert extract_answer("lowercase_phrase", "Not   spam!") == "not spam"
    assert extract_answer("json_canonical", '{"b": 1.0, "a": 2}') == '{"a":2,"b":1}'
    assert extract_answer("integer_list", "2, 3, 5, 7") == "2,3,5,7"
    assert extract_answer("nfc_lower_trimmed_no_period", "The cat sleeps.") == "the cat sleeps"
    assert extract_answer("none", "anything") is None


def test_same_day_metrics_and_receipt_rate() -> None:
    suite = load_and_verify_suite(PROMPTS_PATH)
    records: list[dict[str, Any]] = []
    for p in suite.prompts:
        for rep in range(1, 6):
            text = "5" if p.extractor == "integer" else "ok"
            # Make R1 differ on rep 5 (both bit and answer)
            if p.id == "R1" and rep == 5:
                text = "10"
            # Make F2 differ on rep 5 (bit only, excluded from answer-match)
            if p.id == "F2" and rep == 5:
                text = "different sentence."
            records.append(_rec(p.id, rep, text, verified=(rep <= 3)))

    m = compute_day_endpoint_metrics(records, suite)
    assert m["availability"]["numerator"] == 120
    assert m["availability"]["denominator"] == 120
    # 22 of 24 prompts matched bit-exact (R1 and F2 differed)
    assert m["same_day_bit_match"]["numerator"] == 22
    assert m["same_day_bit_match"]["denominator"] == 24
    # 22 of 23 prompts matched answer (R1 differed; F2 excluded from denominator)
    assert m["same_day_answer_match"]["numerator"] == 22
    assert m["same_day_answer_match"]["denominator"] == 23
    # 3 of 5 reps verified -> 72 / 120 = 60.0%
    assert m["receipt_verification"]["numerator"] == 72
    assert m["receipt_verification"]["denominator"] == 120
    assert m["receipt_verification"]["pct"] == 60.0


def test_30_day_baseline_drift_and_identity_change() -> None:
    suite = load_and_verify_suite(PROMPTS_PATH)

    def make_day(date: str, drift_ids: set[str], fp: str) -> dict[str, Any]:
        recs = []
        for p in suite.prompts:
            for rep in range(1, 6):
                txt = "99" if (p.id in drift_ids and rep == 1) else "5"
                recs.append(_rec(p.id, rep, txt, verified=True, fp=fp))
        m = compute_day_endpoint_metrics(recs, suite)
        return {
            "date": date,
            "endpoints": {"ep1": {"status": "completed", "metrics": m}},
        }

    d0 = make_day("2026-12-19", set(), "fp-a")
    d1 = make_day("2026-12-20", {"R1", "R2", "R3"}, "fp-b")
    rolling = compute_rolling_30d_metrics([d0, d1], "ep1", suite, window_days=30)

    assert rolling["days_recorded"] == 2
    assert rolling["baseline_date"] == "2026-12-19"
    # Day 1 vs Day 0: 21 of 24 prompts matched -> 87.5% match, 12.5% drift
    assert rolling["baseline_30d_bit_match"]["numerator"] == 21
    assert rolling["baseline_30d_bit_match"]["denominator"] == 24
    assert rolling["baseline_30d_bit_match"]["pct"] == 87.5
    assert rolling["baseline_30d_drift_pct"] == 12.5
    assert rolling["identity_change_days"] == 1


def test_wilson_ci_bounds() -> None:
    low, high = wilson_ci_95(24, 24)
    assert low is not None and high is not None
    assert 80.0 < low < 100.0
    assert high == 100.0
    assert wilson_ci_95(0, 0) == (None, None)

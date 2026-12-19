"""Objective stability metrics and 95% Wilson confidence intervals per docs/DESIGN.md."""

from __future__ import annotations

import math
from typing import Any

from runner.config import MIN_REPEATS_FOR_PROMPT, SUMMARY_EXCLUDED_ENDPOINT_DAYS
from runner.extractors import UNPARSED, extract_answer
from runner.manifest import PromptSuite


def wilson_ci_95(successes: int, total: int) -> tuple[float | None, float | None]:
    """Return 95% Wilson score interval (percentage 0..100), or (None, None) if total == 0."""
    if total <= 0:
        return (None, None)
    z = 1.959963984540054
    p = successes / total
    denom = 1.0 + (z * z) / total
    center = (p + (z * z) / (2.0 * total)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * total)) / total)) / denom
    low = max(0.0, (center - margin) * 100.0)
    high = min(100.0, (center + margin) * 100.0)
    return (round(low, 2), round(high, 2))


def _ratio_block(numerator: int, denominator: int) -> dict[str, Any]:
    if denominator <= 0:
        return {
            "numerator": 0,
            "denominator": 0,
            "pct": None,
            "ci95_low": None,
            "ci95_high": None,
        }
    pct = round((numerator / denominator) * 100.0, 2)
    low, high = wilson_ci_95(numerator, denominator)
    return {
        "numerator": numerator,
        "denominator": denominator,
        "pct": pct,
        "ci95_low": low,
        "ci95_high": high,
    }


def _answers_match(ans_a: str, sha_a: str, ans_b: str, sha_b: str) -> bool:
    """Per DESIGN.md §1.7(b): unparsed matches only if both unparsed and byte-identical."""
    if ans_a == UNPARSED or ans_b == UNPARSED:
        return ans_a == UNPARSED and ans_b == UNPARSED and sha_a == sha_b
    return ans_a == ans_b


def compute_day_endpoint_metrics(
    records: list[dict[str, Any]],
    suite: PromptSuite,
) -> dict[str, Any]:
    """Compute same-day repeatability, answer-match, receipt coverage, and availability for one endpoint-day."""
    prompt_map = {p.id: p for p in suite.prompts}
    by_prompt: dict[str, list[dict[str, Any]]] = {p.id: [] for p in suite.prompts}
    for rec in records:
        pid = rec.get("prompt_id")
        if pid in by_prompt:
            by_prompt[pid].append(rec)

    attempted = len(records)
    successful = [r for r in records if r.get("status") == "ok"]
    successful_count = len(successful)
    length_finishes = sum(1 for r in successful if r.get("finish_reason") == "length")
    verified_receipts = sum(
        1 for r in successful if (r.get("receipt_verification") or {}).get("verified") is True
    )

    sw_bit_match = 0
    sw_bit_counted = 0
    sw_ans_match = 0
    sw_ans_counted = 0
    reference_by_prompt: dict[str, dict[str, Any]] = {}

    for pid, spec in prompt_map.items():
        prompt_recs = sorted(by_prompt[pid], key=lambda r: int(r.get("repetition", 0)))
        ok_recs = [r for r in prompt_recs if r.get("status") == "ok"]

        # Repetition 1 is the pre-registered day reference output
        rep1 = next((r for r in ok_recs if int(r.get("repetition", 0)) == 1), None)
        if rep1 is not None:
            ans1 = extract_answer(spec.extractor, rep1.get("output_text", ""))
            reference_by_prompt[pid] = {
                "output_sha256": rep1["output_sha256"],
                "answer": ans1,
                "returned_model": rep1.get("returned_model"),
                "system_fingerprint": rep1.get("system_fingerprint"),
            }

        if len(ok_recs) < MIN_REPEATS_FOR_PROMPT:
            continue

        sw_bit_counted += 1
        hashes = {r["output_sha256"] for r in ok_recs}
        if len(hashes) == 1:
            sw_bit_match += 1

        if not spec.exclude_from_answer_match:
            sw_ans_counted += 1
            extracted = [
                (extract_answer(spec.extractor, r.get("output_text", "")), r["output_sha256"])
                for r in ok_recs
            ]
            first_ans, first_sha = extracted[0]
            if all(
                _answers_match(first_ans or UNPARSED, first_sha, a or UNPARSED, s)
                for a, s in extracted[1:]
            ):
                sw_ans_match += 1

    identities = sorted(
        {
            (r.get("returned_model") or "", r.get("system_fingerprint") or "")
            for r in successful
            if r.get("returned_model") or r.get("system_fingerprint")
        }
    )

    return {
        "availability": _ratio_block(successful_count, attempted),
        "same_day_bit_match": _ratio_block(sw_bit_match, sw_bit_counted),
        "same_day_answer_match": _ratio_block(sw_ans_match, sw_ans_counted),
        "receipt_verification": _ratio_block(verified_receipts, successful_count),
        "length_finish_count": length_finishes,
        "served_identities": [
            {"returned_model": m, "system_fingerprint": fp} for m, fp in identities
        ],
        "reference_by_prompt": reference_by_prompt,
    }


def compute_rolling_30d_metrics(
    daily_runs: list[dict[str, Any]],
    endpoint_id: str,
    suite: PromptSuite,
    *,
    window_days: int = 30,
) -> dict[str, Any]:
    """Compute rolling 30-day summary metrics including baseline drift vs Day 0."""
    prompt_map = {p.id: p for p in suite.prompts}
    recent = sorted(daily_runs, key=lambda d: d["date"])[-window_days:]

    excluded = SUMMARY_EXCLUDED_ENDPOINT_DAYS.get(endpoint_id, {})
    active_days = [
        d
        for d in recent
        if endpoint_id in d.get("endpoints", {})
        and d["endpoints"][endpoint_id].get("status") == "completed"
        and d["date"] not in excluded
    ]

    if not active_days:
        return {
            "days_recorded": 0,
            "baseline_date": None,
            "same_day_bit_match": _ratio_block(0, 0),
            "same_day_answer_match": _ratio_block(0, 0),
            "baseline_30d_bit_match": _ratio_block(0, 0),
            "baseline_30d_drift_pct": None,
            "baseline_30d_answer_match": _ratio_block(0, 0),
            "receipt_verification": _ratio_block(0, 0),
            "availability": _ratio_block(0, 0),
            "identity_change_days": 0,
            "length_finish_count": 0,
            "daily_series": [],
        }

    baseline_day = active_days[0]
    baseline_date = baseline_day["date"]
    baseline_ep = baseline_day["endpoints"][endpoint_id]
    baseline_refs = baseline_ep.get("metrics", {}).get("reference_by_prompt", {})
    baseline_ids = {
        (x.get("returned_model") or "", x.get("system_fingerprint") or "")
        for x in baseline_ep.get("metrics", {}).get("served_identities", [])
    }

    sw_bit_num = sw_bit_den = 0
    sw_ans_num = sw_ans_den = 0
    dod_bit_num = dod_bit_den = 0
    dod_ans_num = dod_ans_den = 0
    rcpt_num = rcpt_den = 0
    avail_num = avail_den = 0
    identity_change_days = 0
    length_finishes = 0
    daily_series: list[dict[str, Any]] = []

    for idx, day in enumerate(active_days):
        ep = day["endpoints"][endpoint_id]
        m = ep.get("metrics", {})
        sw_bit_num += m["same_day_bit_match"]["numerator"]
        sw_bit_den += m["same_day_bit_match"]["denominator"]
        sw_ans_num += m["same_day_answer_match"]["numerator"]
        sw_ans_den += m["same_day_answer_match"]["denominator"]
        rcpt_num += m["receipt_verification"]["numerator"]
        rcpt_den += m["receipt_verification"]["denominator"]
        avail_num += m["availability"]["numerator"]
        avail_den += m["availability"]["denominator"]
        length_finishes += int(m.get("length_finish_count", 0))

        day_ids = {
            (x.get("returned_model") or "", x.get("system_fingerprint") or "")
            for x in m.get("served_identities", [])
        }
        identity_changed = bool(idx > 0 and day_ids and baseline_ids and day_ids != baseline_ids)
        if identity_changed:
            identity_change_days += 1

        day_dod_num = day_dod_den = 0
        if idx > 0:
            day_refs = m.get("reference_by_prompt", {})
            for pid, spec in prompt_map.items():
                if pid not in baseline_refs or pid not in day_refs:
                    continue
                b_ref = baseline_refs[pid]
                d_ref = day_refs[pid]
                day_dod_den += 1
                dod_bit_den += 1
                if d_ref["output_sha256"] == b_ref["output_sha256"]:
                    day_dod_num += 1
                    dod_bit_num += 1

                if not spec.exclude_from_answer_match:
                    dod_ans_den += 1
                    if _answers_match(
                        b_ref.get("answer") or UNPARSED,
                        b_ref["output_sha256"],
                        d_ref.get("answer") or UNPARSED,
                        d_ref["output_sha256"],
                    ):
                        dod_ans_num += 1

        day_dod_pct = round((day_dod_num / day_dod_den) * 100.0, 2) if day_dod_den > 0 else None
        day_drift_pct = round(100.0 - day_dod_pct, 2) if day_dod_pct is not None else None
        daily_series.append(
            {
                "date": day["date"],
                "same_day_bit_match_pct": m["same_day_bit_match"]["pct"],
                "baseline_bit_match_pct": day_dod_pct,
                "baseline_drift_pct": day_drift_pct,
                "receipt_verification_pct": m["receipt_verification"]["pct"],
                "identity_change": identity_changed,
            }
        )

    dod_bit_block = _ratio_block(dod_bit_num, dod_bit_den)
    baseline_drift_pct = (
        round(100.0 - dod_bit_block["pct"], 2) if dod_bit_block["pct"] is not None else None
    )

    return {
        "days_recorded": len(active_days),
        "baseline_date": baseline_date,
        "same_day_bit_match": _ratio_block(sw_bit_num, sw_bit_den),
        "same_day_answer_match": _ratio_block(sw_ans_num, sw_ans_den),
        "baseline_30d_bit_match": dod_bit_block,
        "baseline_30d_drift_pct": baseline_drift_pct,
        "baseline_30d_answer_match": _ratio_block(dod_ans_num, dod_ans_den),
        "receipt_verification": _ratio_block(rcpt_num, rcpt_den),
        "availability": _ratio_block(avail_num, avail_den),
        "identity_change_days": identity_change_days,
        "length_finish_count": length_finishes,
        "daily_series": daily_series,
    }

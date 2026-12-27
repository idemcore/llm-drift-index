"""CLI entrypoint for the Public LLM API Drift Index runner."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

from runner.config import (
    DEFAULT_REPEATS,
    DEFAULT_SEED,
    DEFAULT_TEMPERATURE,
    DEFAULT_TOP_P,
    DEFAULT_WINDOW_DAYS,
    INCIDENT_NOTES,
    SUMMARY_EXCLUDED_ENDPOINT_DAYS,
    MAX_DAILY_CALLS_PER_ENDPOINT,
    PROTOCOL_VERSION,
    SCHEMA_VERSION,
    EndpointConfig,
    default_panel,
)
from runner.manifest import PromptSuite, load_and_verify_suite
from runner.metrics import compute_day_endpoint_metrics, compute_rolling_30d_metrics
from runner.receipt import canonical_json, is_real_idemcore_receipt
from runner.providers import DryRunFixtureEngine, call_endpoint, has_credentials

_SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"fw_[A-Za-z0-9_-]{20,}"),
    re.compile(r"idem_[A-Za-z0-9_-]{20,}"),
)


_PUBLIC_CRYPTO_FIELDS = frozenset(
    {"signature", "signature_b64", "signature_hex", "public_key", "x", "output_sha256",
     "output_text_hash", "prompt_hash", "params_hash", "weights_hash", "output_token_hash",
     "chain_digest", "log_chain", "engine_build", "suite_sha256", "sha256"}
)


def _strip_public_crypto(obj: Any) -> Any:
    """Drop public signature/key/hash values, whose random base64url text can resemble key prefixes."""
    if isinstance(obj, dict):
        return {k: _strip_public_crypto(v) for k, v in obj.items() if k not in _PUBLIC_CRYPTO_FIELDS}
    if isinstance(obj, list):
        return [_strip_public_crypto(v) for v in obj]
    return obj


def assert_no_secret_leaks(text: str) -> None:
    try:
        scanned = json.dumps(_strip_public_crypto(json.loads(text)), ensure_ascii=False)
    except ValueError:
        scanned = text
    for pat in _SECRET_PATTERNS:
        if pat.search(scanned):
            raise RuntimeError(f"Secret-like token pattern detected in output: {pat.pattern}")


def _endpoint_meta(ep: EndpointConfig) -> dict[str, Any]:
    return {
        "id": ep.id,
        "provider": ep.provider,
        "display_name": ep.display_name,
        "model_id": ep.model_id,
        "panel_group": ep.panel_group,
        "weights_family": ep.weights_family,
        "seed_supported": ep.seed_supported,
        "supports_receipts": ep.supports_receipts,
    }


#: Marker stored in place of a signed receipt payload in public daily files.
PUBLIC_RECEIPT_STORAGE = "blackbox_summary"

#: Receipt fields that are safe to publish as a black-box summary (identifiers, model,
#: timestamp and the output binding hash). The full signed payload is never written.
_PUBLIC_RECEIPT_FIELDS = (
    "receipt_version",
    "receipt_id",
    "issued_at",
    "model_id",
    "privacy",
    "output_text_hash",
    "key_id",
)


def public_receipt_view(receipt: Any) -> Any:
    """Return the public black-box view of a receipt.

    Real signed receipts are replaced by a summary: the allow-listed fields above plus
    receipt_sha256, the SHA-256 of the canonical JSON of the complete signed receipt
    as received. Synthetic dry-run receipts and already summarised receipts are unchanged.
    """
    if not isinstance(receipt, dict):
        return receipt
    if receipt.get("storage") == PUBLIC_RECEIPT_STORAGE:
        return receipt
    if not is_real_idemcore_receipt(receipt):
        return receipt
    view: dict[str, Any] = {"storage": PUBLIC_RECEIPT_STORAGE}
    for key in _PUBLIC_RECEIPT_FIELDS:
        if key in receipt:
            view[key] = receipt[key]
    view["receipt_sha256"] = hashlib.sha256(canonical_json(receipt)).hexdigest()
    return view


def _record_from_outcome(prompt: Any, rep: int, outcome: Any) -> dict[str, Any]:
    return {
        "prompt_id": prompt.id,
        "category": prompt.category,
        "repetition": rep,
        "status": outcome.status,
        "http_status": outcome.http_status,
        "output_text": outcome.output_text,
        "output_sha256": outcome.output_sha256,
        "returned_model": outcome.returned_model,
        "system_fingerprint": outcome.system_fingerprint,
        "provider_request_id": outcome.provider_request_id,
        "finish_reason": outcome.finish_reason,
        "usage": outcome.usage,
        "http_metadata": outcome.http_metadata,
        "t_sent_utc": outcome.t_sent_utc,
        "t_received_utc": outcome.t_received_utc,
        "attempt": outcome.attempt,
        "error": outcome.error,
        "receipt_verification": outcome.receipt_verification,
        "receipt": public_receipt_view(outcome.receipt),
        "receipt_disclosure": outcome.receipt_disclosure,
        "share_url": outcome.share_url,
    }


def run_daily(
    *,
    prompts_path: Path,
    data_dir: Path,
    run_date: str | None = None,
    dry_run: bool = False,
    repeats: int = DEFAULT_REPEATS,
    panel: list[EndpointConfig] | None = None,
    max_calls_per_endpoint: int = MAX_DAILY_CALLS_PER_ENDPOINT,
    workers: int = 1,
    overwrite: bool = False,
) -> dict[str, Any]:
    suite: PromptSuite = load_and_verify_suite(prompts_path)
    endpoints = panel if panel is not None else default_panel()
    today = run_date or dt.datetime.now(dt.UTC).strftime("%Y-%m-%d")
    daily_path = data_dir / "daily" / f"{today}.json"
    if not dry_run and not overwrite and daily_path.exists():
        # A live daily file is written once per UTC day; later runs on the same day
        # leave it untouched unless --overwrite is given explicitly.
        existing = json.loads(daily_path.read_text(encoding="utf-8"))
        latest_path = data_dir / "latest.json"
        latest_doc = (
            json.loads(latest_path.read_text(encoding="utf-8")) if latest_path.exists() else None
        )
        return {
            "daily": existing,
            "latest": latest_doc,
            "has_completed_endpoints": bool(existing.get("has_completed_endpoints")),
            "skipped_existing": True,
        }
    started_utc = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    dry_engine = DryRunFixtureEngine() if dry_run else None
    endpoint_results: dict[str, Any] = {}
    any_completed = False
    n_workers = max(1, min(int(workers), 8))

    for ep in endpoints:
        if not dry_run and not has_credentials(ep):
            endpoint_results[ep.id] = {
                **_endpoint_meta(ep),
                "status": "skipped_no_key",
                "missing_env_vars": list(ep.env_vars),
                "records": [],
                "metrics": None,
            }
            continue

        tasks = [(prompt, rep) for prompt in suite.prompts for rep in range(1, repeats + 1)]
        if len(tasks) > max_calls_per_endpoint:
            raise RuntimeError(
                f"Daily call ceiling ({max_calls_per_endpoint}) exceeded for {ep.id}"
            )

        def _run_one(item: tuple[Any, int]) -> dict[str, Any]:
            prompt, rep = item
            outcome = call_endpoint(
                ep,
                suite.system_message,
                prompt,
                rep,
                today,
                dry_run_engine=dry_engine,
            )
            return _record_from_outcome(prompt, rep, outcome)

        if n_workers == 1:
            records = [_run_one(t) for t in tasks]
        else:
            with ThreadPoolExecutor(max_workers=n_workers) as pool:
                records = list(pool.map(_run_one, tasks))

        metrics = compute_day_endpoint_metrics(records, suite)
        any_completed = True
        endpoint_results[ep.id] = {
            **_endpoint_meta(ep),
            "status": "completed",
            "records": records,
            "metrics": metrics,
        }

    finished_utc = dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    daily_payload = {
        "schema_version": SCHEMA_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "suite_version": suite.suite_version,
        "suite_sha256": suite.bundle_sha256,
        "date": today,
        "dry_run": dry_run,
        "started_at_utc": started_utc,
        "finished_at_utc": finished_utc,
        "parameters": {
            "temperature": DEFAULT_TEMPERATURE,
            "top_p": DEFAULT_TOP_P,
            "seed": DEFAULT_SEED,
            "repeats": repeats,
        },
        "has_completed_endpoints": any_completed,
        "endpoints": endpoint_results,
    }

    daily_dir = data_dir / "daily"
    daily_dir.mkdir(parents=True, exist_ok=True)
    daily_text = json.dumps(daily_payload, indent=2, ensure_ascii=False) + "\n"
    assert_no_secret_leaks(daily_text)

    if any_completed or dry_run:
        (daily_dir / f"{today}.json").write_text(daily_text, encoding="utf-8")

    daily_files = sorted(daily_dir.glob("*.json"))
    loaded_days: list[dict[str, Any]] = []
    for f in daily_files:
        doc = json.loads(f.read_text(encoding="utf-8"))
        if bool(doc.get("dry_run")) == bool(dry_run):
            loaded_days.append(doc)

    latest = build_latest_summary(
        suite=suite,
        endpoints=endpoints,
        daily_runs=loaded_days,
        dry_run=dry_run,
        updated_at_utc=finished_utc if loaded_days else None,
    )
    latest_text = json.dumps(latest, indent=2, ensure_ascii=False) + "\n"
    assert_no_secret_leaks(latest_text)
    (data_dir / "latest.json").write_text(latest_text, encoding="utf-8")

    return {"daily": daily_payload, "latest": latest, "has_completed_endpoints": any_completed}


def build_latest_summary(
    *,
    suite: PromptSuite,
    endpoints: list[EndpointConfig],
    daily_runs: list[dict[str, Any]],
    dry_run: bool = False,
    updated_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build the rolling latest.json summary consumed by idemcore.net/drift."""
    sorted_days = sorted(daily_runs, key=lambda d: d["date"])[-DEFAULT_WINDOW_DAYS:]
    dates = [d["date"] for d in sorted_days]
    endpoint_summaries: list[dict[str, Any]] = []

    for ep in endpoints:
        rolling = compute_rolling_30d_metrics(
            sorted_days, ep.id, suite, window_days=DEFAULT_WINDOW_DAYS
        )
        latest_status = "awaiting_first_run"
        if sorted_days:
            last_ep = sorted_days[-1].get("endpoints", {}).get(ep.id)
            if last_ep:
                latest_status = last_ep.get("status", "awaiting_first_run")
        endpoint_summaries.append(
            {
                **_endpoint_meta(ep),
                "status": latest_status,
                **rolling,
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "suite_version": suite.suite_version,
        "suite_sha256": suite.bundle_sha256,
        "prompt_count": len(suite.prompts),
        "repeats_per_day": DEFAULT_REPEATS,
        "window_days": DEFAULT_WINDOW_DAYS,
        "dry_run": dry_run,
        "status": "active" if sorted_days else "awaiting_first_run",
        "updated_at_utc": updated_at_utc,
        "days_recorded": len(sorted_days),
        "baseline_date": dates[0] if dates else None,
        "latest_date": dates[-1] if dates else None,
        "summary_exclusions": [
            {"endpoint_id": ep_id, "date": date, "reason": reason}
            for ep_id, days_map in sorted(SUMMARY_EXCLUDED_ENDPOINT_DAYS.items())
            for date, reason in sorted(days_map.items())
            if date in dates
        ],
        "incident_notes": [
            dict(note) for note in INCIDENT_NOTES
        ],
        "disclosure": (
            "This index is operated by Idemcore (MATEIAM COMPANY LIMITED), "
            "which is also one of the measured providers."
        ),
        "endpoints": endpoint_summaries,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the Public LLM API Drift Index.")
    parser.add_argument(
        "--prompts",
        type=Path,
        default=Path("prompts/v1.json"),
        help="Path to frozen prompt suite manifest (default: prompts/v1.json)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="Directory for daily/ and latest.json output (default: data)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=None,
        help="Optional override output directory (recommended for --dry-run)",
    )
    parser.add_argument("--date", type=str, default=None, help="Override UTC run date YYYY-MM-DD")
    parser.add_argument(
        "--repeats", type=int, default=DEFAULT_REPEATS, help="Same-window repeats per prompt"
    )
    parser.add_argument(
        "--endpoint",
        action="append",
        default=None,
        help="Optional endpoint id filter (may be repeated)",
    )
    parser.add_argument(
        "--max-calls",
        type=int,
        default=MAX_DAILY_CALLS_PER_ENDPOINT,
        help="Per-endpoint call ceiling (default: MAX_DAILY_CALLS_PER_ENDPOINT)",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Concurrent workers per endpoint (1-8, default: 1)",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace an existing live daily file for the same UTC date (default: keep it)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run offline with deterministic/drifting fixtures; never calls live APIs",
    )
    args = parser.parse_args(argv)

    target_dir = args.output_dir
    if target_dir is None:
        target_dir = Path("/tmp/llm-drift-index-dry-run") if args.dry_run else args.data_dir

    panel = default_panel()
    if args.endpoint:
        wanted = set(args.endpoint)
        panel = [ep for ep in panel if ep.id in wanted]
        if not panel:
            raise SystemExit(f"No matching endpoints for {sorted(wanted)}")

    result = run_daily(
        prompts_path=args.prompts,
        data_dir=target_dir,
        run_date=args.date,
        dry_run=args.dry_run,
        repeats=args.repeats,
        panel=panel,
        max_calls_per_endpoint=args.max_calls,
        workers=args.workers,
        overwrite=args.overwrite,
    )
    if result.get("skipped_existing"):
        print(
            json.dumps(
                {
                    "date": result["daily"]["date"],
                    "dry_run": args.dry_run,
                    "output_dir": str(target_dir),
                    "skipped_existing": True,
                }
            )
        )
        return 0
    completed = [
        ep_id
        for ep_id, info in result["daily"]["endpoints"].items()
        if info["status"] == "completed"
    ]
    skipped = [
        ep_id
        for ep_id, info in result["daily"]["endpoints"].items()
        if info["status"] == "skipped_no_key"
    ]
    print(
        json.dumps(
            {
                "date": result["daily"]["date"],
                "dry_run": args.dry_run,
                "output_dir": str(target_dir),
                "completed": completed,
                "skipped_no_key": skipped,
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

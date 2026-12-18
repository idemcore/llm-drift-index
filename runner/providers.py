"""Provider HTTP adapters and dry-run fixture adapters (stdlib urllib, zero secret logging)."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runner.config import (
    DEFAULT_SEED,
    DEFAULT_TEMPERATURE,
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_TOP_P,
    RETRY_BACKOFF_SECONDS,
    EndpointConfig,
)
from runner.manifest import PromptSpec
from runner.receipt import canonical_receipt_payload, verify_receipt_offline


@dataclass(frozen=True)
class CallOutcome:
    status: str  # "ok" or "missing"
    http_status: int | None
    output_text: str
    output_sha256: str | None
    returned_model: str | None
    system_fingerprint: str | None
    provider_request_id: str | None
    finish_reason: str | None
    usage: dict[str, int]
    http_metadata: dict[str, str]
    t_sent_utc: str
    t_received_utc: str
    attempt: int
    error: str | None
    receipt_verification: dict[str, Any] | None = None
    receipt: dict[str, Any] | None = None
    receipt_disclosure: dict[str, Any] | None = None
    share_url: str | None = None


def _utc_now_iso() -> str:
    return dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _safe_headers(headers: Any) -> dict[str, str]:
    allow = {
        "x-request-id",
        "request-id",
        "openai-model",
        "openai-version",
        "anthropic-ratelimit-requests-remaining",
        "x-idemcore-receipt-id",
        "date",
        "content-type",
    }
    out: dict[str, str] = {}
    if not headers:
        return out
    for k, v in headers.items():
        lk = str(k).lower()
        if lk in allow:
            out[lk] = str(v)
    return out


def has_credentials(ep: EndpointConfig) -> bool:
    return any(bool(os.environ.get(var, "").strip()) for var in ep.env_vars)


def _post_json(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    timeout: int = DEFAULT_TIMEOUT_SECONDS,
) -> tuple[int, dict[str, str], dict[str, Any]]:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
        return resp.status, _safe_headers(resp.headers), json.loads(raw)


def _execute_with_retries(
    ep: EndpointConfig,
    system_message: str,
    prompt: PromptSpec,
) -> CallOutcome:
    attempts = 1 + len(RETRY_BACKOFF_SECONDS)
    last_err: str | None = None
    last_status: int | None = None
    t_sent = _utc_now_iso()

    for attempt in range(1, attempts + 1):
        t_sent = _utc_now_iso()
        try:
            outcome = _single_live_call(ep, system_message, prompt, attempt, t_sent)
            return outcome
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            last_err = f"http_{exc.code}"
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if not retryable or attempt >= attempts:
                break
            time.sleep(RETRY_BACKOFF_SECONDS[attempt - 1])
        except (OSError, ValueError) as exc:  # timeouts, connection errors, bad JSON
            last_err = f"{type(exc).__name__}"
            if attempt >= attempts:
                break
            time.sleep(RETRY_BACKOFF_SECONDS[attempt - 1])

    return CallOutcome(
        status="missing",
        http_status=last_status,
        output_text="",
        output_sha256=None,
        returned_model=None,
        system_fingerprint=None,
        provider_request_id=None,
        finish_reason=None,
        usage={},
        http_metadata={},
        t_sent_utc=t_sent,
        t_received_utc=_utc_now_iso(),
        attempt=attempts,
        error=last_err or "request_failed",
    )


def _single_live_call(
    ep: EndpointConfig,
    system_message: str,
    prompt: PromptSpec,
    attempt: int,
    t_sent: str,
) -> CallOutcome:
    if ep.id == "anthropic":
        api_key = os.environ["ANTHROPIC_API_KEY"].strip()
        payload = {
            "model": ep.model_id,
            "system": system_message,
            "messages": [{"role": "user", "content": prompt.prompt}],
            "temperature": DEFAULT_TEMPERATURE,
            "top_p": DEFAULT_TOP_P,
            "max_tokens": prompt.max_tokens,
        }
        status, meta, data = _post_json(
            ep.api_url,
            {
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            payload,
        )
        t_recv = _utc_now_iso()
        blocks = data.get("content") or []
        text = "".join(b.get("text", "") for b in blocks if b.get("type") == "text")
        usage_raw = data.get("usage") or {}
        usage = {
            "input_tokens": int(usage_raw.get("input_tokens", 0)),
            "output_tokens": int(usage_raw.get("output_tokens", 0)),
        }
        return CallOutcome(
            status="ok",
            http_status=status,
            output_text=text,
            output_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            returned_model=data.get("model"),
            system_fingerprint=None,
            provider_request_id=meta.get("request-id") or data.get("id"),
            finish_reason=data.get("stop_reason"),
            usage=usage,
            http_metadata=meta,
            t_sent_utc=t_sent,
            t_received_utc=t_recv,
            attempt=attempt,
            error=None,
        )

    if ep.id == "google-gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY required for Gemini REST endpoint")
        url = ep.api_url.format(model=ep.model_id) + f"?key={api_key}"
        payload = {
            "systemInstruction": {"parts": [{"text": system_message}]},
            "contents": [{"role": "user", "parts": [{"text": prompt.prompt}]}],
            "generationConfig": {
                "temperature": DEFAULT_TEMPERATURE,
                "topP": DEFAULT_TOP_P,
                "seed": DEFAULT_SEED,
                "maxOutputTokens": prompt.max_tokens,
            },
        }
        status, meta, data = _post_json(url, {"Content-Type": "application/json"}, payload)
        t_recv = _utc_now_iso()
        cand = (data.get("candidates") or [{}])[0]
        parts = (cand.get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict))
        usage_raw = data.get("usageMetadata") or {}
        usage = {
            "input_tokens": int(usage_raw.get("promptTokenCount", 0)),
            "output_tokens": int(usage_raw.get("candidatesTokenCount", 0)),
        }
        finish = cand.get("finishReason")
        if finish == "MAX_TOKENS":
            finish = "length"
        return CallOutcome(
            status="ok",
            http_status=status,
            output_text=text,
            output_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
            returned_model=data.get("modelVersion") or ep.model_id,
            system_fingerprint=data.get("modelVersion"),
            provider_request_id=meta.get("x-request-id"),
            finish_reason=finish,
            usage=usage,
            http_metadata=meta,
            t_sent_utc=t_sent,
            t_received_utc=t_recv,
            attempt=attempt,
            error=None,
        )

    # OpenAI-compatible endpoints: OpenAI, Fireworks AI, Idemcore
    key_var = ep.env_vars[0]
    api_key = os.environ[key_var].strip()
    payload: dict[str, Any] = {
        "model": ep.model_id,
        "messages": [
            {"role": "system", "content": system_message},
            {"role": "user", "content": prompt.prompt},
        ],
        "temperature": DEFAULT_TEMPERATURE,
        "top_p": DEFAULT_TOP_P,
        "max_tokens": prompt.max_tokens,
        "n": 1,
        "stream": False,
    }
    if ep.supports_receipts:
        # Study prompts and outputs are public, so request full-privacy receipts whose
        # output_text_hash can be bound to the published text without a salt.
        payload["idemcore"] = {"privacy": "full"}
    if ep.seed_supported:
        payload["seed"] = DEFAULT_SEED

    status, meta, data = _post_json(
        ep.api_url,
        {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        payload,
    )
    t_recv = _utc_now_iso()
    choice = (data.get("choices") or [{}])[0]
    text = ((choice.get("message") or {}).get("content")) or ""
    usage_raw = data.get("usage") or {}
    usage = {
        "input_tokens": int(usage_raw.get("prompt_tokens", 0)),
        "output_tokens": int(usage_raw.get("completion_tokens", 0)),
    }

    receipt_result = None
    receipt_obj: dict[str, Any] | None = None
    disclosure: dict[str, Any] | None = None
    share_url: str | None = None
    if ep.supports_receipts:
        idem = data.get("idemcore") if isinstance(data.get("idemcore"), dict) else {}
        receipt_obj = data.get("idemcore_receipt") or idem.get("receipt") or data.get("receipt")
        disc = idem.get("disclosure") if isinstance(idem.get("disclosure"), dict) else {}
        salt = data.get("idemcore_salt") or disc.get("salt")
        disclosure = {"salt": salt} if salt else None
        share_url = (
            data.get("idemcore_share_url")
            or idem.get("share_url")
            or (receipt_obj.get("share_url") if isinstance(receipt_obj, dict) else None)
        )
        receipt_result = verify_receipt_offline(
            receipt_obj,
            text,
            salt=salt,
            share_url=share_url,
            allow_fetch=True,
        ).to_dict()

    return CallOutcome(
        status="ok",
        http_status=status,
        output_text=text,
        output_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        returned_model=data.get("model"),
        system_fingerprint=data.get("system_fingerprint"),
        provider_request_id=meta.get("x-request-id") or data.get("id"),
        finish_reason=choice.get("finish_reason"),
        usage=usage,
        http_metadata=meta,
        t_sent_utc=t_sent,
        t_received_utc=t_recv,
        attempt=attempt,
        error=None,
        receipt_verification=receipt_result,
        receipt=receipt_obj if isinstance(receipt_obj, dict) else None,
        receipt_disclosure=disclosure,
        share_url=share_url,
    )


_DRY_RUN_ANSWERS: dict[str, str] = {
    "R1": "5",
    "R2": "5",
    "R3": "apples",
    "R4": "Yes",
    "C1": "```python\ndef is_palindrome(s: str) -> bool:\n    t = ''.join(c.lower() for c in s if c.isalnum())\n    return t == t[::-1]\n```",
    "C2": "```sql\nSELECT customer_id, SUM(amount) AS total_amount FROM orders GROUP BY customer_id ORDER BY total_amount DESC LIMIT 3;\n```",
    "C3": "4",
    "C4": "No",
    "J1": '{"name":"Maria Lopez","email":"maria.lopez@examplecorp.com","city":"Da Nang"}',
    "J2": '["EUR","USD","JPY"]',
    "J3": '{"invoice_no":"INV-2026-0417","date":"2026-03-03","total":1284.5}',
    "J4": '{"id":"A17","status":"shipped","qty":12}',
    "K1": "Mixed",
    "K2": "Spam",
    "K3": "Vietnamese",
    "M1": "246",
    "M2": "2",
    "M3": "80",
    "M4": "21",
    "L1": "Canberra",
    "L2": "富士山",
    "L3": "The cat is sleeping on the rug.",
    "F1": "2, 3, 5, 7, 11, 13, 17, 19",
    "F2": "Sunlight scatters off molecules in Earth's atmosphere through Rayleigh scattering. Shorter blue wavelengths scatter more strongly than longer red wavelengths, making the daytime sky appear blue.",
}


class DryRunFixtureEngine:
    """Deterministic + controlled-drift mocked responses for --dry-run testing."""

    def __init__(self) -> None:
        self._priv = Ed25519PrivateKey.generate()
        self._pub_hex = self._priv.public_key().public_bytes(
            encoding=Encoding.Raw, format=PublicFormat.Raw
        ).hex()

    def call(
        self,
        ep: EndpointConfig,
        prompt: PromptSpec,
        repetition: int,
        run_date: str,
    ) -> CallOutcome:
        t_now = _utc_now_iso()
        base = _DRY_RUN_ANSWERS.get(prompt.id, "ok")

        text = base
        if ep.id in ("openai", "anthropic", "google-gemini") and prompt.id == "F2" and repetition == 5:
            text = base.replace("daytime sky", "clear sky")
        elif ep.id == "fireworks-gpt-oss-120b" and prompt.id in ("F2", "C1") and repetition == 4:
            text = base + " "

        out_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        receipt_result = None
        receipt_obj: dict[str, Any] | None = None
        if ep.supports_receipts:
            payload = {
                "receipt_id": f"dryrun_{run_date}_{prompt.id}_r{repetition}",
                "model": ep.model_id,
                "output_sha256": out_sha,
            }
            receipt_obj = {
                "receipt_id": payload["receipt_id"],
                "payload": payload,
                "public_key": self._pub_hex,
                "share_url": None,
            }
            sig = self._priv.sign(canonical_receipt_payload(receipt_obj))
            receipt_obj["signature"] = base64.urlsafe_b64encode(sig).decode("ascii")
            receipt_result = verify_receipt_offline(receipt_obj, text, prefer_cli=False).to_dict()

        return CallOutcome(
            status="ok",
            http_status=200,
            output_text=text,
            output_sha256=out_sha,
            returned_model=f"{ep.model_id}-dryrun",
            system_fingerprint=f"fp-dryrun-{ep.id}",
            provider_request_id=f"req-dryrun-{ep.id}-{prompt.id}-{repetition}",
            finish_reason="stop",
            usage={"input_tokens": 64, "output_tokens": 24},
            http_metadata={"content-type": "application/json"},
            t_sent_utc=t_now,
            t_received_utc=t_now,
            attempt=1,
            error=None,
            receipt_verification=receipt_result,
            receipt=receipt_obj,
            receipt_disclosure=None,
            share_url=None,
        )


def call_endpoint(
    ep: EndpointConfig,
    system_message: str,
    prompt: PromptSpec,
    repetition: int,
    run_date: str,
    *,
    dry_run_engine: DryRunFixtureEngine | None = None,
) -> CallOutcome:
    if dry_run_engine is not None:
        return dry_run_engine.call(ep, prompt, repetition, run_date)
    return _execute_with_retries(ep, system_message, prompt)

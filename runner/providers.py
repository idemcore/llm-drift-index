"""Provider HTTP adapters and dry-run fixture adapters (stdlib urllib, zero secret logging)."""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runner.config import (
    DEFAULT_SEED,
    DEFAULT_TEMPERATURE,
    DEFAULT_TIMEOUT_SECONDS,
    DEFAULT_TOP_P,
    RETRY_AFTER_MAX_ATTEMPTS,
    RETRY_AFTER_MAX_DELAY_SECONDS,
    RETRY_AFTER_TOTAL_WAIT_SECONDS,
    RETRY_BACKOFF_SECONDS,
    WARMING_UP_DEFAULT_WAIT_SECONDS,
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
        "retry-after",
    }
    out: dict[str, str] = {}
    if not headers:
        return out
    for k, v in headers.items():
        lk = str(k).lower()
        if lk in allow:
            out[lk] = str(v)
    return out


# --- Google Vertex AI authentication (service-account JSON -> OAuth2 access token) ---
# Credentials come only from the environment: GCP_VERTEX_SA_JSON holds either the
# service-account JSON itself (GitHub Actions secret) or a path to it;
# GOOGLE_APPLICATION_CREDENTIALS holds a path (standard Google convention) and may
# also hold the JSON. project_id is read from the JSON at runtime, never hardcoded.

VERTEX_SA_ENV_VARS = ("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS")
DEFAULT_VERTEX_LOCATION = "us-central1"
DEFAULT_VERTEX_CLAUDE_LOCATION = "global"
FALLBACK_VERTEX_CLAUDE_LOCATION = "us-east5"
_VERTEX_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_DEFAULT_TOKEN_URI = "https://oauth2.googleapis.com/token"
_vertex_token_cache: dict[str, tuple[str, float]] = {}


def vertex_credentials_configured() -> bool:
    return any(bool(os.environ.get(v, "").strip()) for v in VERTEX_SA_ENV_VARS)


def _load_vertex_service_account() -> dict[str, Any]:
    source = ""
    for var in VERTEX_SA_ENV_VARS:
        source = os.environ.get(var, "").strip()
        if source:
            break
    if not source:
        raise ValueError("vertex_credentials_missing")
    raw = source
    if not source.startswith("{"):
        try:
            with open(source, encoding="utf-8") as fh:
                raw = fh.read()
        except OSError:
            raise ValueError("vertex_credentials_unreadable") from None
    try:
        info = json.loads(raw)
    except ValueError:
        raise ValueError("vertex_credentials_invalid_json") from None
    if not isinstance(info, dict) or info.get("type") != "service_account":
        raise ValueError("vertex_credentials_not_service_account")
    for field in ("project_id", "client_email", "private_key"):
        if not str(info.get(field, "")).strip():
            raise ValueError("vertex_credentials_incomplete")
    return info


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _service_account_jwt(sa: dict[str, Any], now: int | None = None) -> str:
    iat = int(time.time()) if now is None else now
    header = {"alg": "RS256", "typ": "JWT"}
    if sa.get("private_key_id"):
        header["kid"] = sa["private_key_id"]
    claims = {
        "iss": sa["client_email"],
        "scope": _VERTEX_SCOPE,
        "aud": sa.get("token_uri") or _DEFAULT_TOKEN_URI,
        "iat": iat,
        "exp": iat + 3600,
    }
    signing_input = (
        _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
        + "."
        + _b64url(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    )
    try:
        key = serialization.load_pem_private_key(sa["private_key"].encode("utf-8"), password=None)
        signature = key.sign(signing_input.encode("ascii"), padding.PKCS1v15(), hashes.SHA256())
    except (ValueError, TypeError):
        raise ValueError("vertex_credentials_bad_private_key") from None
    return signing_input + "." + _b64url(signature)


def _vertex_access_token(sa: dict[str, Any]) -> str:
    cache_key = hashlib.sha256(
        (sa["client_email"] + "|" + str(sa.get("private_key_id", ""))).encode("utf-8")
    ).hexdigest()
    cached = _vertex_token_cache.get(cache_key)
    if cached and cached[1] > time.time() + 120:
        return cached[0]
    body = urllib.parse.urlencode(
        {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": _service_account_jwt(sa),
        }
    ).encode("ascii")
    req = urllib.request.Request(
        sa.get("token_uri") or _DEFAULT_TOKEN_URI,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT_SECONDS) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    token = data.get("access_token")
    if not token:
        raise ValueError("vertex_token_missing")
    _vertex_token_cache[cache_key] = (token, time.time() + int(data.get("expires_in", 3600)))
    return token


def vertex_generate_content_url(project_id: str, model_id: str, location: str | None = None) -> str:
    loc = (location or os.environ.get("DRIFT_VERTEX_LOCATION", "") or DEFAULT_VERTEX_LOCATION).strip()
    host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
    model = model_id.split("/")[-1]
    return (
        f"https://{host}/v1/projects/{urllib.parse.quote(project_id, safe='')}"
        f"/locations/{urllib.parse.quote(loc, safe='')}/publishers/google/models/{model}:generateContent"
    )


def vertex_openapi_chat_url(project_id: str, location: str | None = None) -> str:
    loc = (location or os.environ.get("DRIFT_VERTEX_OPENAPI_LOCATION", "") or "global").strip()
    host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
    return (
        f"https://{host}/v1/projects/{urllib.parse.quote(project_id, safe='')}"
        f"/locations/{urllib.parse.quote(loc, safe='')}/endpoints/openapi/chat/completions"
    )


def vertex_anthropic_raw_predict_url(
    project_id: str, model_id: str, location: str | None = None
) -> str:
    loc = (
        location
        or os.environ.get("VERTEX_CLAUDE_LOCATION", "")
        or os.environ.get("DRIFT_VERTEX_CLAUDE_LOCATION", "")
        or DEFAULT_VERTEX_CLAUDE_LOCATION
    ).strip()
    host = "aiplatform.googleapis.com" if loc == "global" else f"{loc}-aiplatform.googleapis.com"
    model = model_id.split("/")[-1]
    return (
        f"https://{host}/v1/projects/{urllib.parse.quote(project_id, safe='')}"
        f"/locations/{urllib.parse.quote(loc, safe='')}/publishers/anthropic/models/{model}:rawPredict"
    )


def _effective_max_tokens(ep: EndpointConfig, prompt: PromptSpec) -> int:
    if ep.min_max_tokens and ep.min_max_tokens > prompt.max_tokens:
        return ep.min_max_tokens
    return prompt.max_tokens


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


def _header_value(headers: Any, name: str) -> str | None:
    if not headers:
        return None
    getter = getattr(headers, "get", None)
    if callable(getter):
        value = getter(name)
        if value is None:
            value = getter(name.lower())
        if value is not None:
            return str(value)
    target = name.lower()
    try:
        items = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if str(key).lower() == target:
            return str(value)
    return None


def parse_retry_after_seconds(headers: Any, *, now: dt.datetime | None = None) -> float | None:
    """Parse a Retry-After header as delay-seconds or an HTTP-date.

    Returns None when the header is absent or unparseable. Negative delays are treated
    as absent so a bad header cannot skip the bounded wait budget.
    """
    raw = _header_value(headers, "Retry-After")
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        seconds = None
    if seconds is not None:
        if seconds < 0:
            return None
        return seconds
    try:
        from email.utils import parsedate_to_datetime

        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, OverflowError, IndexError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    current = now or dt.datetime.now(dt.UTC)
    return max(0.0, (when - current).total_seconds())


def _read_http_error_body(exc: urllib.error.HTTPError) -> str:
    fp = getattr(exc, "fp", None)
    if fp is None:
        return ""
    try:
        raw = fp.read()
    except (OSError, ValueError):
        return ""
    if isinstance(raw, bytes):
        return raw.decode("utf-8", errors="replace")
    return str(raw or "")


def error_code_from_body(body: str) -> str | None:
    """Return a public error code from a JSON error body, if present."""
    if not body:
        return None
    try:
        data = json.loads(body)
    except ValueError:
        return None
    if not isinstance(data, dict):
        return None
    err = data.get("error")
    if isinstance(err, dict) and err.get("code") is not None:
        return str(err.get("code"))
    if data.get("code") is not None:
        return str(data.get("code"))
    return None


def is_cold_start_503(status: int | None, retry_after: float | None, body: str) -> bool:
    """True for HTTP 503 responses that advertise Retry-After or code warming_up."""
    if status != 503:
        return False
    if retry_after is not None:
        return True
    return error_code_from_body(body) == "warming_up"


def cold_start_wait_seconds(retry_after: float | None, waited_so_far: float) -> float | None:
    """Return the next cold-start wait, or None when the bounded budget is exhausted."""
    remaining = RETRY_AFTER_TOTAL_WAIT_SECONDS - waited_so_far
    if remaining <= 0:
        return None
    if retry_after is not None and retry_after > 0:
        requested = retry_after
    else:
        requested = float(WARMING_UP_DEFAULT_WAIT_SECONDS)
    return min(requested, float(RETRY_AFTER_MAX_DELAY_SECONDS), remaining)


def _execute_with_retries(
    ep: EndpointConfig,
    system_message: str,
    prompt: PromptSpec,
) -> CallOutcome:
    default_attempts = 1 + len(RETRY_BACKOFF_SECONDS)
    last_err: str | None = None
    last_status: int | None = None
    last_meta: dict[str, str] = {}
    t_sent = _utc_now_iso()
    attempt = 0
    waited = 0.0

    while True:
        attempt += 1
        t_sent = _utc_now_iso()
        try:
            outcome = _single_live_call(ep, system_message, prompt, attempt, t_sent)
            return outcome
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            last_err = f"http_{exc.code}"
            last_meta = _safe_headers(exc.headers)
            body = _read_http_error_body(exc)
            retry_after = parse_retry_after_seconds(exc.headers)
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if is_cold_start_503(exc.code, retry_after, body):
                if attempt >= RETRY_AFTER_MAX_ATTEMPTS:
                    break
                wait = cold_start_wait_seconds(retry_after, waited)
                if wait is None:
                    break
                time.sleep(wait)
                waited += wait
                continue
            if not retryable or attempt >= default_attempts:
                break
            time.sleep(RETRY_BACKOFF_SECONDS[attempt - 1])
        except (OSError, ValueError) as exc:  # timeouts, connection errors, bad JSON
            last_err = f"{type(exc).__name__}"
            if attempt >= default_attempts:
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
        http_metadata=last_meta,
        t_sent_utc=t_sent,
        t_received_utc=_utc_now_iso(),
        attempt=attempt,
        error=last_err or "request_failed",
    )


def _extract_openai_message_text(choice: dict[str, Any]) -> tuple[str, str | None]:
    """Extract text from an OpenAI-compatible choice, handling reasoning models cleanly.

    Reasoning models (e.g. Vertex openai/gpt-oss-120b-maas) can return content=None with
    reasoning_content populated if truncated before emitting the final answer. Never
    silently collapse a reasoning-only response into an empty string.
    """
    msg = choice.get("message") or {}
    content = msg.get("content")
    reasoning = msg.get("reasoning_content")
    finish_reason = choice.get("finish_reason")
    if isinstance(content, str) and content != "":
        return content, finish_reason
    if isinstance(reasoning, str) and reasoning != "":
        return f"[reasoning_only]\n{reasoning}", finish_reason or "length"
    return "", finish_reason


def _single_live_call(
    ep: EndpointConfig,
    system_message: str,
    prompt: PromptSpec,
    attempt: int,
    t_sent: str,
) -> CallOutcome:
    max_tokens = _effective_max_tokens(ep, prompt)

    if ep.id == "anthropic":
        if vertex_credentials_configured():
            sa = _load_vertex_service_account()
            token = _vertex_access_token(sa)
            explicit_loc = (
                os.environ.get("VERTEX_CLAUDE_LOCATION", "").strip()
                or os.environ.get("DRIFT_VERTEX_CLAUDE_LOCATION", "").strip()
            )
            locations = (
                [explicit_loc]
                if explicit_loc
                else [DEFAULT_VERTEX_CLAUDE_LOCATION, FALLBACK_VERTEX_CLAUDE_LOCATION]
            )
            # Claude Sonnet 5.5 rejects an explicit non-default "temperature"
            # (HTTP 400), so the sampling parameters are omitted and the
            # provider default applies.
            payload = {
                "anthropic_version": "vertex-2023-10-16",
                "system": system_message,
                "messages": [{"role": "user", "content": prompt.prompt}],
                "max_tokens": max_tokens,
            }
            headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            }
            status = 0
            meta: dict[str, str] = {}
            data: dict[str, Any] = {}
            for idx, loc in enumerate(locations):
                url = vertex_anthropic_raw_predict_url(sa["project_id"], ep.model_id, location=loc)
                try:
                    status, meta, data = _post_json(url, headers, payload)
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 404 and idx + 1 < len(locations):
                        continue
                    raise
        else:
            api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
            if not api_key:
                raise ValueError("Anthropic credentials required (Vertex SA JSON or ANTHROPIC_API_KEY)")
            direct_model = ep.model_id.replace("@", "-")
            payload = {
                "model": direct_model,
                "system": system_message,
                "messages": [{"role": "user", "content": prompt.prompt}],
                "max_tokens": max_tokens,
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

    if ep.id.startswith("google-gemini"):
        if vertex_credentials_configured():
            # Vertex AI path (service account); project_id comes from the SA JSON.
            sa = _load_vertex_service_account()
            url = vertex_generate_content_url(sa["project_id"], ep.model_id)
            gemini_headers = {
                "Content-Type": "application/json",
                "Authorization": f"Bearer {_vertex_access_token(sa)}",
            }
        else:
            # Google AI Studio (Gemini Developer API) fallback for external auditors.
            api_key = os.environ.get("GEMINI_API_KEY", "").strip()
            if not api_key:
                raise ValueError("Gemini credentials required (Vertex SA JSON or GEMINI_API_KEY)")
            url = ep.api_url.format(model=ep.model_id)
            gemini_headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        payload = {
            "systemInstruction": {"parts": [{"text": system_message}]},
            "contents": [{"role": "user", "parts": [{"text": prompt.prompt}]}],
            "generationConfig": {
                "temperature": DEFAULT_TEMPERATURE,
                "topP": DEFAULT_TOP_P,
                "seed": DEFAULT_SEED,
                "maxOutputTokens": max_tokens,
            },
        }
        status, meta, data = _post_json(url, gemini_headers, payload)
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

    # OpenAI-compatible endpoints: Vertex AI OpenAPI (gpt-oss-120b-maas), Idemcore, or OpenAI
    if ep.id == "vertex-gpt-oss-120b":
        sa = _load_vertex_service_account()
        url = vertex_openapi_chat_url(sa["project_id"])
        auth_token = _vertex_access_token(sa)
    else:
        key_var = ep.env_vars[0]
        auth_token = os.environ[key_var].strip()
        url = ep.api_url

    payload = {
        "model": ep.model_id,
        "messages": [
            {"role": "system", "content": system_message},
            {"role": "user", "content": prompt.prompt},
        ],
        "temperature": DEFAULT_TEMPERATURE,
        "top_p": DEFAULT_TOP_P,
        "max_tokens": max_tokens,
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
        url,
        {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {auth_token}",
        },
        payload,
    )
    t_recv = _utc_now_iso()
    choice = (data.get("choices") or [{}])[0]
    text, finish_reason = _extract_openai_message_text(choice)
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
        finish_reason=finish_reason,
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
        if ep.id in ("anthropic", "google-gemini-flash", "google-gemini-pro") and prompt.id == "F2" and repetition == 5:
            text = base.replace("daytime sky", "clear sky")
        elif ep.id == "vertex-gpt-oss-120b" and prompt.id in ("F2", "C1") and repetition == 4:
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

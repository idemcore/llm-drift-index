"""Offline receipt verification for the LLM API Drift Index.

Two receipt shapes are accepted:

* Idemcore receipts (receipt_version r1, r2 or r6-draft), as returned in
  idemcore_receipt / idemcore.receipt of a chat completion. The Ed25519 signature
  covers b"idemcore-receipt/r1\n" followed by the canonical JSON of the receipt
  without "signature". The signing key is resolved from key_id against a key set
  (published GET /v1/keys, an injected key set, or the bundled public keys). The
  recorded output text is bound through the tagged output_text_hash.
* Synthetic dry-run receipts (payload + inline public_key + output_sha256),
  used by --dry-run fixtures so no live key material is needed.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import struct
import unicodedata
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

SIG_DOMAIN = b"idemcore-receipt/r1\n"
REAL_RECEIPT_VERSIONS = ("r1", "r2", "r6-draft")

#: Public halves of the Idemcore receipt-signing keys, as bundled by the open-source
#: Idemcore SDKs so receipts can be checked offline. Override with
#: DRIFT_IDEMCORE_KEYS_FILE / DRIFT_IDEMCORE_KEYS_JSON or fetch GET /v1/keys.
BUNDLED_PUBLIC_KEYS: list[dict[str, str]] = [
    {
        "kty": "OKP",
        "crv": "Ed25519",
        "x": "AdQX-eipjpmqi4GDvqYHIep2Vb7l5Vas4xncNN453OY",
        "kid": "ed25519:2fab59995ac55e4f",
    },
]

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_WS = re.compile(
    "[\t\n\v\f\r \u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+"
)


@dataclass(frozen=True)
class ReceiptVerificationResult:
    present: bool
    verified: bool
    verifier: str
    reason: str
    receipt_id: str | None = None
    share_url: str | None = None
    signature_valid: bool = False
    output_bound: bool | None = None
    key_id: str | None = None
    key_source: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class KeySet:
    """Mapping key_id -> raw Ed25519 public key bytes, with a source label."""

    keys: dict[str, bytes] = field(default_factory=dict)
    source: str = "none"

    def get(self, key_id: str) -> bytes | None:
        return self.keys.get(key_id)


def b64u_decode(value: str) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", value):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def key_id_for(public_key: bytes) -> str:
    return "ed25519:" + hashlib.sha256(public_key).hexdigest()[:16]


def _jwk_list(payload: Any) -> list[Any]:
    if payload is None:
        return []
    if isinstance(payload, dict):
        if isinstance(payload.get("keys"), list):
            return list(payload["keys"])
        if isinstance(payload.get("data"), (list, dict)):
            return _jwk_list(payload["data"])
        if "x" in payload or "public_key" in payload:
            return [payload]
        return []
    if isinstance(payload, list):
        return list(payload)
    return []


def load_keyset(payload: Any, source: str = "injected") -> KeySet:
    """Build a key set from a JWKS ({"keys": [...]}), a list of JWKs, or one JWK."""
    ks = KeySet(source=source)
    for item in _jwk_list(payload):
        if not isinstance(item, dict):
            continue
        raw: bytes | None = None
        if item.get("kty") == "OKP" and item.get("crv") == "Ed25519" and isinstance(item.get("x"), str):
            try:
                raw = b64u_decode(item["x"])
            except (ValueError, binascii.Error):
                raw = None
        elif isinstance(item.get("public_key"), str):
            try:
                raw = bytes.fromhex(item["public_key"])
            except ValueError:
                raw = None
        if raw is None or len(raw) != 32:
            continue
        kid = item.get("kid") or item.get("key_id") or key_id_for(raw)
        ks.keys[str(kid)] = raw
    return ks


def resolve_keyset(injected: Any = None, *, allow_fetch: bool = False) -> KeySet:
    """Resolve the trusted key set: injected payload, env file/JSON, optional /v1/keys, bundled."""
    if injected is not None:
        if isinstance(injected, KeySet):
            return injected
        return load_keyset(injected, "injected")
    path = os.environ.get("DRIFT_IDEMCORE_KEYS_FILE", "").strip()
    if path and Path(path).is_file():
        return load_keyset(json.loads(Path(path).read_text(encoding="utf-8")), "keys_file")
    inline = os.environ.get("DRIFT_IDEMCORE_KEYS_JSON", "").strip()
    if inline:
        return load_keyset(json.loads(inline), "keys_json")
    if allow_fetch:
        fetched = fetch_published_keys()
        if fetched is not None and fetched.keys:
            return fetched
    return load_keyset(BUNDLED_PUBLIC_KEYS, "bundled")


def fetch_published_keys(timeout: int = 20) -> KeySet | None:
    """Fetch the published key set from GET /v1/keys (uses IDEMCORE_API_KEY if set)."""
    url = os.environ.get("DRIFT_IDEMCORE_KEYS_URL", "https://api.idemcore.net/v1/keys")
    headers = {"Accept": "application/json"}
    api_key = os.environ.get("IDEMCORE_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    try:
        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return load_keyset(json.loads(resp.read().decode("utf-8")), "published_v1_keys")
    except (urllib.error.URLError, ValueError, TimeoutError, OSError):
        return None


def _whole_numbers(obj: Any) -> Any:
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, float):
        if obj.is_integer():
            return int(obj)
        raise ValueError("numbers in a receipt must be whole numbers")
    if isinstance(obj, list):
        return [_whole_numbers(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _whole_numbers(v) for k, v in obj.items()}
    return obj


def canonical_json(obj: Any) -> bytes:
    """Canonical JSON: keys sorted, no whitespace, non-ASCII literal, whole numbers in plain form."""
    return json.dumps(
        _whole_numbers(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def signing_payload(receipt: dict[str, Any]) -> bytes:
    return SIG_DOMAIN + canonical_json({k: v for k, v in receipt.items() if k != "signature"})


def normalize_text(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFC", text)).strip(" ")


def tagged_text_hash(text: str, salt: bytes) -> str:
    h = hashlib.sha256(b"idemcore/text/r1\x00")
    for p in (salt, normalize_text(text).encode("utf-8")):
        h.update(struct.pack("<Q", len(p)))
        h.update(p)
    return h.hexdigest()


def _salt_bytes(salt: str | bytes | None) -> bytes | None:
    if salt is None:
        return None
    if isinstance(salt, bytes):
        return salt
    return b64u_decode(salt)


def is_real_idemcore_receipt(receipt: dict[str, Any]) -> bool:
    return receipt.get("receipt_version") in REAL_RECEIPT_VERSIONS or (
        "output_text_hash" in receipt and "key_id" in receipt
    )


def canonical_receipt_payload(receipt: dict[str, Any]) -> bytes:
    """Signed bytes of a synthetic dry-run receipt (payload object, canonical JSON)."""
    if isinstance(receipt.get("payload"), dict):
        return canonical_json(receipt["payload"])
    unsigned = {
        k: v
        for k, v in receipt.items()
        if k not in ("signature", "signature_b64", "signature_hex", "public_key", "share_url")
    }
    return canonical_json(unsigned)


def _decode_legacy(value: str) -> bytes:
    cleaned = value.strip()
    if all(c in "0123456789abcdefABCDEF" for c in cleaned) and len(cleaned) % 2 == 0:
        return bytes.fromhex(cleaned)
    padding = "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + padding)
    except (ValueError, binascii.Error):
        return base64.b64decode(cleaned + padding)


def _verify_real(
    receipt: dict[str, Any],
    output_text: str | None,
    *,
    keys: Any,
    salt: str | bytes | None,
    share_url: str | None,
    allow_fetch: bool,
) -> ReceiptVerificationResult:
    receipt_id = receipt.get("receipt_id")
    key_id = receipt.get("key_id")
    keyset = resolve_keyset(keys, allow_fetch=allow_fetch)

    def result(
        verified: bool,
        reason: str,
        *,
        sig_ok: bool = False,
        bound: bool | None = None,
    ) -> ReceiptVerificationResult:
        return ReceiptVerificationResult(
            present=True,
            verified=verified,
            verifier="ed25519",
            reason=reason,
            receipt_id=receipt_id,
            share_url=share_url,
            signature_valid=sig_ok,
            output_bound=bound,
            key_id=key_id,
            key_source=keyset.source,
        )

    sig_raw = receipt.get("signature")
    if not isinstance(sig_raw, str) or not isinstance(key_id, str):
        return result(False, "missing_key_or_signature")
    pub = keyset.get(key_id)
    if pub is None:
        return result(False, "unknown_key_id")
    try:
        sig = b64u_decode(sig_raw)
        if len(sig) != 64:
            return result(False, "invalid_signature")
        Ed25519PublicKey.from_public_bytes(pub).verify(sig, signing_payload(receipt))
    except InvalidSignature:
        return result(False, "invalid_signature")
    except (ValueError, TypeError, binascii.Error):
        return result(False, "invalid_signature")

    if output_text is None:
        # Signature checked, but the published text is not bound: not counted as coverage.
        return result(False, "output_text_not_provided", sig_ok=True)
    claimed = receipt.get("output_text_hash")
    if not isinstance(claimed, str) or not _HEX64.match(claimed):
        return result(False, "missing_output_text_hash", sig_ok=True, bound=False)
    if receipt.get("privacy") == "full":
        salt_b = b""
    else:
        try:
            salt_b = _salt_bytes(salt)
        except (ValueError, binascii.Error):
            return result(False, "salt_invalid", sig_ok=True, bound=False)
        if salt_b is None:
            return result(False, "salt_required_for_hash_only", sig_ok=True, bound=False)
    if tagged_text_hash(output_text, salt_b) != claimed:
        return result(False, "output_text_hash_mismatch", sig_ok=True, bound=False)
    return result(True, "ok", sig_ok=True, bound=True)


def _verify_legacy(receipt: dict[str, Any], output_text: str) -> ReceiptVerificationResult:
    receipt_id = receipt.get("receipt_id") or receipt.get("id")
    share_url = receipt.get("share_url")
    payload_obj = receipt.get("payload") if isinstance(receipt.get("payload"), dict) else receipt
    claimed_sha = payload_obj.get("output_sha256")

    def fail(reason: str) -> ReceiptVerificationResult:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519-dryrun",
            reason=reason,
            receipt_id=receipt_id,
            share_url=share_url,
        )

    if not claimed_sha:
        return fail("missing_output_sha256")
    if claimed_sha != hashlib.sha256(output_text.encode("utf-8")).hexdigest():
        return fail("output_sha256_mismatch")
    pub_raw = receipt.get("public_key")
    sig_raw = receipt.get("signature") or receipt.get("signature_b64") or receipt.get("signature_hex")
    if not pub_raw or not sig_raw:
        return fail("missing_key_or_signature")
    try:
        pub_key = Ed25519PublicKey.from_public_bytes(_decode_legacy(str(pub_raw)))
        pub_key.verify(_decode_legacy(str(sig_raw)), canonical_receipt_payload(receipt))
    except InvalidSignature:
        return fail("invalid_signature")
    except (ValueError, TypeError, binascii.Error) as exc:
        return fail("verification_error:" + type(exc).__name__)
    return ReceiptVerificationResult(
        present=True,
        verified=True,
        verifier="ed25519-dryrun",
        reason="ok",
        receipt_id=receipt_id,
        share_url=share_url,
        signature_valid=True,
        output_bound=True,
    )


def verify_receipt_offline(
    receipt: dict[str, Any] | None,
    output_text: str | None,
    *,
    keys: Any = None,
    salt: str | bytes | None = None,
    share_url: str | None = None,
    allow_fetch: bool = False,
    prefer_cli: bool = True,
) -> ReceiptVerificationResult:
    """Verify a receipt offline and bind it to the recorded output text."""
    del prefer_cli  # kept for call compatibility
    if not receipt or not isinstance(receipt, dict):
        return ReceiptVerificationResult(
            present=False, verified=False, verifier="none", reason="missing_receipt"
        )
    if is_real_idemcore_receipt(receipt):
        return _verify_real(
            receipt,
            output_text,
            keys=keys,
            salt=salt,
            share_url=share_url or receipt.get("share_url"),
            allow_fetch=allow_fetch,
        )
    return _verify_legacy(receipt, output_text or "")


def verify_signature_entry(receipt: dict[str, Any], *, keys: Any = None) -> ReceiptVerificationResult:
    """Check the signature over a real receipt without output binding."""
    return _verify_real(receipt, None, keys=keys, salt=None, share_url=None, allow_fetch=False)

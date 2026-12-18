"""Tests for offline L1 receipt Ed25519 verification."""

from __future__ import annotations

import base64
import hashlib
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runner.receipt import canonical_receipt_payload, verify_receipt_offline


def _make_signed_receipt(output_text: str) -> dict[str, Any]:
    priv = Ed25519PrivateKey.generate()
    pub_hex = priv.public_key().public_bytes(encoding=Encoding.Raw, format=PublicFormat.Raw).hex()
    out_sha = hashlib.sha256(output_text.encode("utf-8")).hexdigest()
    receipt: dict[str, Any] = {
        "receipt_id": "rcpt_test_001",
        "payload": {
            "receipt_id": "rcpt_test_001",
            "model": "gpt-oss-120b",
            "output_sha256": out_sha,
        },
        "public_key": pub_hex,
        "share_url": "https://idemcore.net/r/rshare_test",
    }
    sig = priv.sign(canonical_receipt_payload(receipt))
    receipt["signature"] = base64.urlsafe_b64encode(sig).decode("ascii")
    return receipt


def test_valid_receipt_passes() -> None:
    receipt = _make_signed_receipt("5")
    res = verify_receipt_offline(receipt, "5", prefer_cli=False)
    assert res.present is True
    assert res.verified is True
    assert res.reason == "ok"


def test_tampered_output_fails() -> None:
    receipt = _make_signed_receipt("5")
    res = verify_receipt_offline(receipt, "6", prefer_cli=False)
    assert res.present is True
    assert res.verified is False
    assert res.reason == "output_sha256_mismatch"


def test_tampered_signature_fails() -> None:
    receipt = _make_signed_receipt("5")
    receipt["signature"] = base64.urlsafe_b64encode(b"\x00" * 64).decode("ascii")
    res = verify_receipt_offline(receipt, "5", prefer_cli=False)
    assert res.present is True
    assert res.verified is False
    assert res.reason == "invalid_signature"


def test_missing_receipt_fails() -> None:
    res = verify_receipt_offline(None, "5", prefer_cli=False)
    assert res.present is False
    assert res.verified is False
    assert res.reason == "missing_receipt"

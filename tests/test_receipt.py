"""Tests for offline receipt verification, including the real public vectors_r2.json receipt."""

from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from runner.receipt import (
    canonical_receipt_payload,
    load_keyset,
    signing_payload,
    tagged_text_hash,
    verify_receipt_offline,
    verify_signature_entry,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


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


def _vectors_r2() -> dict[str, Any]:
    return json.loads((FIXTURES / "vectors_r2.json").read_text(encoding="utf-8"))


def test_real_public_vectors_r2_signature_verifies_with_published_key() -> None:
    v = _vectors_r2()
    receipt = v["receipt"]
    assert receipt["receipt_version"] == "r2"
    assert "output_text_hash" in receipt and "public_key" not in receipt
    assert signing_payload(receipt).startswith(b"idemcore-receipt/r1\n")
    res = verify_signature_entry(receipt, keys={"keys": [v["public_jwk"]]})
    assert res.present is True
    assert res.signature_valid is True
    assert res.reason == "output_text_not_provided"
    assert res.key_id == v["public_jwk"]["kid"]
    assert res.key_source == "injected"


def test_real_public_vectors_r2_tamper_and_unknown_key_fail() -> None:
    v = _vectors_r2()
    tampered = copy.deepcopy(v["receipt"])
    tampered["output_text_hash"] = "0" * 64
    assert verify_signature_entry(tampered, keys=[v["public_jwk"]]).reason == "invalid_signature"
    other = load_keyset(
        [{"kty": "OKP", "crv": "Ed25519", "x": "AdQX-eipjpmqi4GDvqYHIep2Vb7l5Vas4xncNN453OY",
          "kid": "ed25519:2fab59995ac55e4f"}]
    )
    res = verify_signature_entry(v["receipt"], keys=other)
    assert res.signature_valid is False
    assert res.reason == "unknown_key_id"


def _real_full_receipt(priv: Ed25519PrivateKey, text: str, privacy: str = "full", salt: bytes = b"") -> dict[str, Any]:
    pub = priv.public_key().public_bytes(encoding=Encoding.Raw, format=PublicFormat.Raw)
    from runner.receipt import key_id_for

    receipt: dict[str, Any] = {
        "receipt_version": "r2",
        "receipt_id": "rcpt_0123456789abcdef01234567",
        "privacy": privacy,
        "model_id": "gpt-oss-120b",
        "output_text_hash": tagged_text_hash(text, salt),
        "key_id": key_id_for(pub),
    }
    sig = priv.sign(signing_payload(receipt))
    receipt["signature"] = base64.urlsafe_b64encode(sig).rstrip(b"=").decode("ascii")
    jwk = {
        "kty": "OKP",
        "crv": "Ed25519",
        "x": base64.urlsafe_b64encode(pub).rstrip(b"=").decode("ascii"),
        "kid": receipt["key_id"],
    }
    receipt["_jwk"] = jwk
    return receipt


def test_real_format_full_receipt_binds_output_text() -> None:
    priv = Ed25519PrivateKey.generate()
    receipt = _real_full_receipt(priv, "Canberra")
    jwk = receipt.pop("_jwk")
    ok = verify_receipt_offline(receipt, "Canberra", keys={"keys": [jwk]})
    assert ok.verified is True and ok.output_bound is True and ok.reason == "ok"
    bad = verify_receipt_offline(receipt, "Sydney", keys={"keys": [jwk]})
    assert bad.verified is False and bad.signature_valid is True
    assert bad.reason == "output_text_hash_mismatch"


def test_real_format_hash_only_receipt_needs_salt() -> None:
    priv = Ed25519PrivateKey.generate()
    salt = bytes(range(16))
    receipt = _real_full_receipt(priv, "5", privacy="hash_only", salt=salt)
    jwk = receipt.pop("_jwk")
    missing = verify_receipt_offline(receipt, "5", keys=[jwk])
    assert missing.verified is False and missing.reason == "salt_required_for_hash_only"
    ok = verify_receipt_offline(
        receipt, "5", keys=[jwk], salt=base64.urlsafe_b64encode(salt).rstrip(b"=").decode()
    )
    assert ok.verified is True


def test_real_format_receipt_without_output_text_hash_is_not_coverage() -> None:
    v = _vectors_r2()
    receipt = copy.deepcopy(v["receipt"])
    receipt.pop("output_text_hash")
    # Removing a signed field breaks the signature; re-sign is impossible without the private key,
    # so check the unbound path through a freshly signed receipt instead.
    priv = Ed25519PrivateKey.generate()
    fresh = _real_full_receipt(priv, "5")
    jwk = fresh.pop("_jwk")
    fresh.pop("output_text_hash")
    fresh["signature"] = base64.urlsafe_b64encode(priv.sign(signing_payload(fresh))).rstrip(b"=").decode()
    res = verify_receipt_offline(fresh, "5", keys=[jwk])
    assert res.signature_valid is True
    assert res.verified is False
    assert res.reason == "missing_output_text_hash"


def test_public_sdk_vectors_with_text_fully_verify() -> None:
    v = json.loads((FIXTURES / "vectors_sdk.json").read_text(encoding="utf-8"))
    for name in ("full_text", "hash_only_text"):
        res = verify_receipt_offline(
            v["receipts"][name], v["output_text"], keys=v["keys"], salt=v["salt_b64u"]
        )
        assert res.verified is True, (name, res.reason)
    tampered = verify_receipt_offline(
        v["receipts"]["tampered"], v["output_text"], keys=v["keys"], salt=v["salt_b64u"]
    )
    assert tampered.verified is False

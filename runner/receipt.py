"""Offline L1 receipt verification helper (idemcore-verifier or Ed25519)."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


@dataclass(frozen=True)
class ReceiptVerificationResult:
    present: bool
    verified: bool
    verifier: str
    reason: str
    receipt_id: str | None = None
    share_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _decode_key_or_sig(value: str) -> bytes:
    cleaned = value.strip()
    if all(c in "0123456789abcdefABCDEF" for c in cleaned) and len(cleaned) % 2 == 0:
        return bytes.fromhex(cleaned)
    padding = "=" * (-len(cleaned) % 4)
    try:
        return base64.urlsafe_b64decode(cleaned + padding)
    except Exception:
        return base64.b64decode(cleaned + padding)


def canonical_receipt_payload(receipt: dict[str, Any]) -> bytes:
    """Return canonical JSON bytes over the signed receipt fields."""
    if isinstance(receipt.get("payload"), dict):
        return json.dumps(
            receipt["payload"], sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    unsigned = {
        k: v
        for k, v in receipt.items()
        if k not in ("signature", "signature_b64", "signature_hex", "public_key", "share_url")
    }
    return json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )


def verify_receipt_offline(
    receipt: dict[str, Any] | None,
    output_text: str,
    *,
    prefer_cli: bool = True,
) -> ReceiptVerificationResult:
    """Verify an L1 receipt offline against the recorded output text."""
    if not receipt or not isinstance(receipt, dict):
        return ReceiptVerificationResult(
            present=False,
            verified=False,
            verifier="none",
            reason="missing_receipt",
        )

    receipt_id = receipt.get("receipt_id") or receipt.get("id")
    share_url = receipt.get("share_url")
    actual_output_sha = hashlib.sha256(output_text.encode("utf-8")).hexdigest()

    # Optional external idemcore-verifier CLI if installed in the environment
    cli_bin = shutil.which("idemcore-verify") if prefer_cli else None
    if cli_bin and receipt.get("format") == "idemcore-v2":
        with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=True) as tf:
            json.dump(receipt, tf)
            tf.flush()
            proc = subprocess.run(
                [cli_bin, tf.name],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0:
                return ReceiptVerificationResult(
                    present=True,
                    verified=True,
                    verifier="idemcore-verify",
                    reason="ok",
                    receipt_id=receipt_id,
                    share_url=share_url,
                )
            return ReceiptVerificationResult(
                present=True,
                verified=False,
                verifier="idemcore-verify",
                reason=f"cli_verify_failed:{proc.returncode}",
                receipt_id=receipt_id,
                share_url=share_url,
            )

    # Built-in Ed25519 offline verification
    payload_obj = receipt.get("payload") if isinstance(receipt.get("payload"), dict) else receipt
    claimed_sha = payload_obj.get("output_sha256")
    if not claimed_sha:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519",
            reason="missing_output_sha256",
            receipt_id=receipt_id,
            share_url=share_url,
        )
    if claimed_sha != actual_output_sha:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519",
            reason="output_sha256_mismatch",
            receipt_id=receipt_id,
            share_url=share_url,
        )

    pub_raw = receipt.get("public_key")
    sig_raw = (
        receipt.get("signature")
        or receipt.get("signature_b64")
        or receipt.get("signature_hex")
    )
    if not pub_raw or not sig_raw:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519",
            reason="missing_key_or_signature",
            receipt_id=receipt_id,
            share_url=share_url,
        )

    try:
        pub_bytes = _decode_key_or_sig(str(pub_raw))
        sig_bytes = _decode_key_or_sig(str(sig_raw))
        pub_key = Ed25519PublicKey.from_public_bytes(pub_bytes)
        pub_key.verify(sig_bytes, canonical_receipt_payload(receipt))
    except InvalidSignature:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519",
            reason="invalid_signature",
            receipt_id=receipt_id,
            share_url=share_url,
        )
    except Exception as exc:
        return ReceiptVerificationResult(
            present=True,
            verified=False,
            verifier="ed25519",
            reason=f"verification_error:{type(exc).__name__}",
            receipt_id=receipt_id,
            share_url=share_url,
        )

    return ReceiptVerificationResult(
        present=True,
        verified=True,
        verifier="ed25519",
        reason="ok",
        receipt_id=receipt_id,
        share_url=share_url,
    )

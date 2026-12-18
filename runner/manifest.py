"""Prompt suite loading and fail-closed SHA-256 manifest verification."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ManifestVerificationError(ValueError):
    """Raised when prompt manifest integrity checks fail."""


@dataclass(frozen=True)
class PromptSpec:
    id: str
    category: str
    prompt: str
    extractor: str
    max_tokens: int
    exclude_from_answer_match: bool
    sha256: str


@dataclass(frozen=True)
class PromptSuite:
    suite_version: str
    protocol_version: str
    system_message: str
    bundle_sha256: str
    prompts: tuple[PromptSpec, ...]


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_prompt_sha256(item: dict[str, Any]) -> str:
    core = {
        "id": item["id"],
        "category": item["category"],
        "prompt": item["prompt"],
        "extractor": item["extractor"],
        "max_tokens": item["max_tokens"],
        "exclude_from_answer_match": item["exclude_from_answer_match"],
    }
    return sha256_hex(canonical_json(core).encode("utf-8"))


def load_and_verify_suite(path: str | Path) -> PromptSuite:
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))

    prompts_raw = raw.get("prompts")
    if not isinstance(prompts_raw, list) or not prompts_raw:
        raise ManifestVerificationError("Prompt suite must contain a non-empty 'prompts' list.")

    expected_count = raw.get("prompt_count")
    if expected_count != len(prompts_raw):
        raise ManifestVerificationError(
            f"prompt_count mismatch: declared {expected_count}, found {len(prompts_raw)}"
        )

    seen_ids: set[str] = set()
    canonical_prompts: list[dict[str, Any]] = []
    parsed_prompts: list[PromptSpec] = []

    for item in prompts_raw:
        pid = item["id"]
        if pid in seen_ids:
            raise ManifestVerificationError(f"Duplicate prompt id: {pid}")
        seen_ids.add(pid)

        computed = compute_prompt_sha256(item)
        declared = item.get("sha256")
        if computed != declared:
            raise ManifestVerificationError(
                f"Prompt {pid} SHA-256 mismatch: expected {declared}, computed {computed}"
            )

        core = {
            "id": pid,
            "category": item["category"],
            "prompt": item["prompt"],
            "extractor": item["extractor"],
            "max_tokens": int(item["max_tokens"]),
            "exclude_from_answer_match": bool(item["exclude_from_answer_match"]),
        }
        canonical_prompts.append(core)
        parsed_prompts.append(PromptSpec(**core, sha256=declared))

    bundle_payload = {
        "suite_version": raw["suite_version"],
        "system_message": raw["system_message"],
        "prompts": canonical_prompts,
    }
    computed_bundle = sha256_hex(canonical_json(bundle_payload).encode("utf-8"))
    declared_bundle = raw.get("bundle_sha256")
    if computed_bundle != declared_bundle:
        raise ManifestVerificationError(
            f"Bundle SHA-256 mismatch: expected {declared_bundle}, computed {computed_bundle}"
        )

    return PromptSuite(
        suite_version=raw["suite_version"],
        protocol_version=raw["protocol_version"],
        system_message=raw["system_message"],
        bundle_sha256=declared_bundle,
        prompts=tuple(parsed_prompts),
    )

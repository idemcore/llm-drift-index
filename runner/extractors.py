"""Deterministic per-prompt answer extractors (no LLM judge)."""

from __future__ import annotations

import json
import re
import unicodedata
from decimal import Decimal, InvalidOperation
from typing import Any

UNPARSED = "__UNPARSED__"

_CODE_FENCE_RE = re.compile(r"\`\`\`(?:[a-zA-Z0-9_+-]+)?\s*\n([\s\S]*?)\`\`\`")
_INT_RE = re.compile(r"^[+-]?\d+$")
_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d+)?|\.\d+)$")


def _normalize_json_numbers(obj: Any) -> Any:
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, (int, float)):
        d = Decimal(str(obj)).normalize()
        if d == d.to_integral_value():
            return int(d)
        return float(d)
    if isinstance(obj, list):
        return [_normalize_json_numbers(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _normalize_json_numbers(v) for k, v in sorted(obj.items())}
    return obj


def extract_answer(extractor: str, text: str) -> str | None:
    """Return canonical extracted answer, UNPARSED if format failed, or None for excluded prompts."""
    if extractor == "none":
        return None

    stripped = text.strip()
    if not stripped:
        return UNPARSED

    if extractor == "integer":
        cleaned = stripped.replace(",", "")
        if _INT_RE.match(cleaned):
            return str(int(cleaned))
        return UNPARSED

    if extractor == "number":
        cleaned = stripped.replace(",", "")
        if _NUM_RE.match(cleaned):
            try:
                d = Decimal(cleaned).normalize()
                if d == d.to_integral_value():
                    return str(int(d))
                return format(d, "f")
            except InvalidOperation:
                return UNPARSED
        return UNPARSED

    if extractor == "lowercase_word":
        cleaned = re.sub(r"[.!?,;:]+$", "", stripped).strip().lower()
        if cleaned and len(cleaned.split()) == 1:
            return cleaned
        return UNPARSED

    if extractor == "lowercase_phrase":
        cleaned = re.sub(r"[.!?]+$", "", stripped).strip().lower()
        cleaned = re.sub(r"\s+", " ", cleaned)
        return cleaned if cleaned else UNPARSED

    if extractor == "code_block":
        m = _CODE_FENCE_RE.search(text)
        if not m:
            return UNPARSED
        lines = [line.rstrip() for line in m.group(1).splitlines()]
        return "\n".join(lines).strip()

    if extractor == "json_canonical":
        candidate = stripped
        m = _CODE_FENCE_RE.search(text)
        if m:
            candidate = m.group(1).strip()
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError:
            return UNPARSED
        normalized = _normalize_json_numbers(parsed)
        return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    if extractor == "nfc_lower_trimmed":
        return unicodedata.normalize("NFC", stripped).lower()

    if extractor == "nfc_trimmed":
        return unicodedata.normalize("NFC", stripped)

    if extractor == "nfc_lower_trimmed_no_period":
        norm = unicodedata.normalize("NFC", stripped).lower()
        return norm[:-1].rstrip() if norm.endswith(".") else norm

    if extractor == "integer_list":
        parts = [p.strip() for p in stripped.split(",")]
        if not parts or any(not _INT_RE.match(p) for p in parts):
            return UNPARSED
        return ",".join(str(int(p)) for p in parts)

    raise ValueError(f"Unknown extractor: {extractor}")

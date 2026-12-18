"""Panel and protocol configuration for the LLM API Drift Index."""

from __future__ import annotations

import os
from dataclasses import dataclass

PROTOCOL_VERSION = "v1"
SCHEMA_VERSION = "1.0"
DEFAULT_TEMPERATURE = 0
DEFAULT_TOP_P = 1
DEFAULT_SEED = 42
DEFAULT_REPEATS = 5
DEFAULT_WINDOW_DAYS = 30
DEFAULT_TIMEOUT_SECONDS = 60
RETRY_BACKOFF_SECONDS = (5, 15)
MIN_REPEATS_FOR_PROMPT = 4
MAX_DAILY_CALLS_PER_ENDPOINT = 240  # 2x ceiling over 24 prompts * 5 repeats


@dataclass(frozen=True)
class EndpointConfig:
    id: str
    provider: str
    display_name: str
    model_id: str
    env_vars: tuple[str, ...]
    panel_group: str  # "mid-tier" or "same-weights-pair"
    weights_family: str | None
    seed_supported: bool
    supports_receipts: bool
    api_url: str


def default_panel() -> list[EndpointConfig]:
    """Return the Mid-tier + same-weights gpt-oss-120b pair panel (alphabetical by provider)."""
    return [
        EndpointConfig(
            id="anthropic",
            provider="Anthropic",
            display_name="Anthropic (Claude Sonnet)",
            model_id=os.environ.get("DRIFT_ANTHROPIC_MODEL", "claude-sonnet-4-5-20250929"),
            env_vars=("ANTHROPIC_API_KEY",),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=False,
            supports_receipts=False,
            api_url="https://api.anthropic.com/v1/messages",
        ),
        EndpointConfig(
            id="fireworks-gpt-oss-120b",
            provider="Fireworks AI",
            display_name="Fireworks AI (gpt-oss-120b)",
            model_id=os.environ.get(
                "DRIFT_FIREWORKS_MODEL", "accounts/fireworks/models/gpt-oss-120b"
            ),
            env_vars=("FIREWORKS_API_KEY",),
            panel_group="same-weights-pair",
            weights_family="gpt-oss-120b",
            seed_supported=True,
            supports_receipts=False,
            api_url="https://api.fireworks.ai/inference/v1/chat/completions",
        ),
        EndpointConfig(
            id="google-gemini",
            provider="Google Gemini",
            display_name="Google Gemini (Flash)",
            model_id=os.environ.get("DRIFT_GEMINI_MODEL", "gemini-2.5-flash"),
            env_vars=("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY"),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=True,
            supports_receipts=False,
            api_url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        ),
        EndpointConfig(
            id="idemcore-gpt-oss-120b",
            provider="Idemcore",
            display_name="Idemcore (gpt-oss-120b)",
            model_id=os.environ.get("DRIFT_IDEMCORE_MODEL", "gpt-oss-120b"),
            env_vars=("IDEMCORE_API_KEY",),
            panel_group="same-weights-pair",
            weights_family="gpt-oss-120b",
            seed_supported=False,
            supports_receipts=True,
            api_url=os.environ.get(
                "DRIFT_IDEMCORE_API_URL", "https://api.idemcore.net/v1/chat/completions"
            ),
        ),
        EndpointConfig(
            id="openai",
            provider="OpenAI",
            display_name="OpenAI (GPT)",
            model_id=os.environ.get("DRIFT_OPENAI_MODEL", "gpt-4.1-2025-04-14"),
            env_vars=("OPENAI_API_KEY",),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=True,
            supports_receipts=False,
            api_url="https://api.openai.com/v1/chat/completions",
        ),
    ]

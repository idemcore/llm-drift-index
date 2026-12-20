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
# HTTP 503 cold-start responses that include Retry-After (or code "warming_up")
# are retried while honoring the header, up to this bounded wait budget.
# Other 429/5xx/timeouts keep the short 2-retry policy above.
RETRY_AFTER_TOTAL_WAIT_SECONDS = 120
RETRY_AFTER_MAX_DELAY_SECONDS = 60
RETRY_AFTER_MAX_ATTEMPTS = 16
WARMING_UP_DEFAULT_WAIT_SECONDS = 15
MIN_REPEATS_FOR_PROMPT = 4
MAX_DAILY_CALLS_PER_ENDPOINT = 240  # 2x ceiling over 24 prompts * 5 repeats

# Endpoint-days left out of the rolling summary in data/latest.json.
# The raw daily files in data/daily/ are kept unchanged for audit.
# claude-sonnet-5-5 on 2026-12-18: every call returned HTTP 400 because the runner
# sent an explicit "temperature" parameter that this model rejects. That runner
# configuration error was fixed in commit d5b62bf before the 2026-12-19 run, so the
# endpoint is counted from 2026-12-19. Each exclusion is listed in data/latest.json.
SUMMARY_EXCLUDED_ENDPOINT_DAYS: dict[str, dict[str, str]] = {
    "anthropic": {
        "2026-12-18": "runner_config_error_fixed_in_d5b62bf",
    },
}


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
    min_max_tokens: int | None = None


def default_panel() -> list[EndpointConfig]:
    """Return the 5-model Mid-tier + same-weights gpt-oss-120b pair panel (alphabetical by provider)."""
    return [
        EndpointConfig(
            id="anthropic",
            provider="Anthropic (via Vertex AI)",
            display_name="Anthropic via Vertex AI (Claude Sonnet 5.5)",
            model_id=os.environ.get("DRIFT_ANTHROPIC_MODEL", "claude-sonnet-5-5"),
            env_vars=("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "ANTHROPIC_API_KEY"),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=False,
            supports_receipts=False,
            api_url="https://api.anthropic.com/v1/messages",
        ),
        EndpointConfig(
            id="google-gemini-flash",
            provider="Google Vertex AI",
            display_name="Google Vertex AI (Gemini 2.5 Flash)",
            model_id=os.environ.get(
                "DRIFT_GEMINI_FLASH_MODEL",
                os.environ.get("DRIFT_GEMINI_MODEL", "gemini-2.5-flash"),
            ),
            env_vars=("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY"),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=True,
            supports_receipts=False,
            api_url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        ),
        EndpointConfig(
            id="google-gemini-pro",
            provider="Google Vertex AI",
            display_name="Google Vertex AI (Gemini 2.5 Pro)",
            model_id=os.environ.get("DRIFT_GEMINI_PRO_MODEL", "gemini-2.5-pro"),
            env_vars=("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY"),
            panel_group="mid-tier",
            weights_family=None,
            seed_supported=True,
            supports_receipts=False,
            api_url="https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            min_max_tokens=2048,
        ),
        EndpointConfig(
            id="vertex-gpt-oss-120b",
            provider="Google Vertex AI",
            display_name="Google Vertex AI (gpt-oss-120b-maas)",
            model_id=os.environ.get("DRIFT_VERTEX_GPT_OSS_MODEL", "openai/gpt-oss-120b-maas"),
            env_vars=("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS"),
            panel_group="same-weights-pair",
            weights_family="gpt-oss-120b",
            seed_supported=True,
            supports_receipts=False,
            api_url="https://aiplatform.googleapis.com/v1/projects/{project}/locations/global/endpoints/openapi/chat/completions",
            min_max_tokens=1024,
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
    ]

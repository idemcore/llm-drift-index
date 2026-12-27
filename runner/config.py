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


# Incident notes published in data/latest.json for transparency.
# Notes are informational only: they never remove an endpoint-day from the rolling
# summary and never change availability or any other metric. Endpoint-days left out
# of the summary are listed separately in SUMMARY_EXCLUDED_ENDPOINT_DAYS above.
# Each note is copied into the "incident_notes" array of data/latest.json.
INCIDENT_NOTES: tuple[dict[str, object], ...] = (
    {
        "endpoint_id": "idemcore-gpt-oss-120b",
        "date": "2026-12-26",
        "kind": "outage",
        "cause": "server_hardware_migration",
        "hardware_from": "NVIDIA H100",
        "hardware_to": "AMD Instinct MI300X",
        "restored_date": "2026-12-27",
        "restored_marker": "identity_change",
        "catchup_path": "data/catchup/2026-12-27-idemcore-gpt-oss-120b.json",
        "catchup_merged_into_incident_date": False,
        "excluded_from_summary": False,
        "availability_adjusted": False,
        "hardware_path": ("NVIDIA H100", "AMD Instinct MI300X", "AWS NVIDIA H100"),
        "returned_to": "AWS NVIDIA H100",
        "returned_date": "2026-12-27",
        "returned_time_of_day": "afternoon",
        "returned_timezone": "ICT",
        "daily_measurement_hardware": {"2026-12-27": "AMD Instinct MI300X"},
        "daily_measurement_window_ict": "11:37-12:16",
        "engine_from": "Core N1",
        "engine_to": "Core N3",
        "engine_last_date_from": "2026-12-25",
        "engine_first_date_to": "2026-12-27",
        "chat_template_date_removed_date": "2026-12-28",
        "chat_template_date_removed_timezone": "ICT",
        "engine_note_en": "Engine upgrade: the daily measurements from 2026-12-18 through 2026-12-25 used Core N1; from 2026-12-27, idemcore-gpt-oss-120b has been served on Core N3 (AMD Instinct MI300X, then AWS NVIDIA H100). On 2026-12-28 (ICT), Idemcore removed the dynamic Current date line from the Core N3 chat template so that prompts are reproducible across days. The default reasoning effort remains medium. All recorded daily measurements remain unchanged and included.",
        "engine_note_vi": "Nâng cấp engine: các bản đo hằng ngày từ 2026-12-18 đến 2026-12-25 sử dụng Core N1; từ 2026-12-27, idemcore-gpt-oss-120b được phục vụ trên Core N3 (AMD Instinct MI300X, sau đó là AWS NVIDIA H100). Ngày 2026-12-28 (giờ ICT), Idemcore đã gỡ dòng ngày động Current date khỏi mẫu chat của Core N3 để prompt có thể tái lập qua nhiều ngày. Mức suy luận mặc định vẫn là medium. Toàn bộ số liệu đo hằng ngày đã ghi nhận được giữ nguyên và không bị loại trừ.",
        "note_en": (
            "idemcore-gpt-oss-120b was unavailable during the 2026-12-26 daily scan window "
            "because the serving hardware was being migrated from NVIDIA H100 to AMD Instinct MI300X. "
            "The endpoint was restored starting 2026-12-27, recorded with an identity_change marker "
            "for the hardware change. A separate catch-up scan is published at "
            "data/catchup/2026-12-27-idemcore-gpt-oss-120b.json; it is not merged into 2026-12-26. "
            "This note is informational only: 2026-12-26 stays in the rolling summary, and "
            "availability and every other metric are not adjusted or excluded. "
            "Later, on the afternoon of 2026-12-27 (ICT), Idemcore moved idemcore-gpt-oss-120b serving "
            "from AMD Instinct MI300X to AWS NVIDIA H100, so the hardware path across these days is "
            "NVIDIA H100 -> AMD Instinct MI300X -> AWS NVIDIA H100. The 2026-12-27 daily measurement "
            "(11:37-12:16 ICT) was taken on AMD Instinct MI300X, before that afternoon return to "
            "AWS NVIDIA H100. "
            "Engine upgrade: the daily measurements from 2026-12-18 through 2026-12-25 used Core N1; from 2026-12-27, idemcore-gpt-oss-120b has been served on Core N3 (AMD Instinct MI300X, then AWS NVIDIA H100). On 2026-12-28 (ICT), Idemcore removed the dynamic Current date line from the Core N3 chat template so that prompts are reproducible across days. The default reasoning effort remains medium. All recorded daily measurements remain unchanged and included."
        ),
        "note_vi": (
            "idemcore-gpt-oss-120b bị gián đoạn trong khung đo hằng ngày ngày 2026-12-26 "
            "do chuyển phần cứng máy chủ phục vụ từ NVIDIA H100 sang AMD Instinct MI300X. "
            "Endpoint được khôi phục từ ngày 2026-12-27, kèm dấu identity_change cho việc đổi phần cứng. "
            "Một bản đo bù riêng được công bố tại "
            "data/catchup/2026-12-27-idemcore-gpt-oss-120b.json; bản đo bù này không được gộp vào ngày 2026-12-26. "
            "Ghi chú này chỉ nhằm minh bạch: ngày 2026-12-26 vẫn được tính trong tổng hợp, "
            "và tỷ lệ khả dụng (Availability) cùng mọi chỉ số khác không bị điều chỉnh hay loại trừ. "
            "Sau đó, vào chiều ngày 2026-12-27 (giờ ICT), Idemcore chuyển phần phục vụ idemcore-gpt-oss-120b "
            "từ AMD Instinct MI300X sang AWS NVIDIA H100, nên lộ trình phần cứng qua các ngày này là "
            "NVIDIA H100 -> AMD Instinct MI300X -> AWS NVIDIA H100. Bản đo hằng ngày ngày 2026-12-27 "
            "(11:37-12:16 ICT) được thực hiện trên AMD Instinct MI300X, trước lần chuyển về "
            "AWS NVIDIA H100 vào buổi chiều. "
            "Nâng cấp engine: các bản đo hằng ngày từ 2026-12-18 đến 2026-12-25 sử dụng Core N1; từ 2026-12-27, idemcore-gpt-oss-120b được phục vụ trên Core N3 (AMD Instinct MI300X, sau đó là AWS NVIDIA H100). Ngày 2026-12-28 (giờ ICT), Idemcore đã gỡ dòng ngày động Current date khỏi mẫu chat của Core N3 để prompt có thể tái lập qua nhiều ngày. Mức suy luận mặc định vẫn là medium. Toàn bộ số liệu đo hằng ngày đã ghi nhận được giữ nguyên và không bị loại trừ."
        ),
    },
)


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

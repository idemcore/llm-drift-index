"""Vertex AI support for Gemini, gpt-oss-120b-maas, and Anthropic Claude (offline; synthetic keys only)."""

from __future__ import annotations

import base64
import io
import json
import urllib.error
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from runner import providers
from runner.config import default_panel
from runner.manifest import PromptSpec

REPO = Path(__file__).resolve().parents[1]


def _synthetic_sa(project_id: str = "example-test-project") -> tuple[dict, rsa.RSAPublicKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    sa = {
        "type": "service_account",
        "project_id": project_id,
        "private_key_id": "abc123",
        "private_key": pem,
        "client_email": f"runner@{project_id}.iam.gserviceaccount.com",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    return sa, key.public_key()


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for v in (
        "GCP_VERTEX_SA_JSON",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "GEMINI_API_KEY",
        "ANTHROPIC_API_KEY",
        "DRIFT_VERTEX_LOCATION",
        "DRIFT_VERTEX_OPENAPI_LOCATION",
        "VERTEX_CLAUDE_LOCATION",
        "DRIFT_VERTEX_CLAUDE_LOCATION",
    ):
        monkeypatch.delenv(v, raising=False)
    providers._vertex_token_cache.clear()


def _ep(ep_id: str):
    return next(e for e in default_panel() if e.id == ep_id)


def _prompt() -> PromptSpec:
    return PromptSpec(
        id="T1", category="test", prompt="Say hi", extractor="raw", max_tokens=16,
        exclude_from_answer_match=False, sha256="0" * 64,
    )


GEMINI_RESPONSE = {
    "candidates": [{"content": {"parts": [{"text": "hi"}]}, "finishReason": "STOP"}],
    "usageMetadata": {"promptTokenCount": 3, "candidatesTokenCount": 1},
    "modelVersion": "gemini-2.5-flash",
}

CLAUDE_RESPONSE = {
    "id": "msg_test_1",
    "model": "claude-sonnet-5-5",
    "content": [{"type": "text", "text": "hi"}],
    "stop_reason": "end_turn",
    "usage": {"input_tokens": 5, "output_tokens": 2},
}

VERTEX_OPENAI_RESPONSE = {
    "id": "chatcmpl_test_1",
    "model": "openai/gpt-oss-120b-maas",
    "choices": [
        {
            "message": {"role": "assistant", "content": "hi", "reasoning_content": "thinking..."},
            "finish_reason": "stop",
        }
    ],
    "usage": {"prompt_tokens": 10, "completion_tokens": 12},
}


class _FakeResp(io.BytesIO):
    status = 200
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_panel_lists_vertex_env_vars_for_all_four_vertex_models() -> None:
    for ep_id, expected_model in (
        ("anthropic", "claude-sonnet-5-5"),
        ("google-gemini-flash", "gemini-2.5-flash"),
        ("google-gemini-pro", "gemini-2.5-pro"),
        ("vertex-gpt-oss-120b", "openai/gpt-oss-120b-maas"),
    ):
        ep = _ep(ep_id)
        assert "GCP_VERTEX_SA_JSON" in ep.env_vars
        assert ep.model_id == expected_model


def test_load_sa_from_inline_json_and_from_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    sa, _ = _synthetic_sa()
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    assert providers._load_vertex_service_account()["project_id"] == sa["project_id"]
    _clear(monkeypatch)
    f = tmp_path / "creds.json"
    f.write_text(json.dumps(sa))
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(f))
    assert providers._load_vertex_service_account()["client_email"] == sa["client_email"]


def test_load_sa_rejects_non_service_account(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps({"type": "authorized_user"}))
    with pytest.raises(ValueError, match="not_service_account"):
        providers._load_vertex_service_account()


def test_jwt_is_rs256_signed_and_scoped() -> None:
    sa, pub = _synthetic_sa()
    token = providers._service_account_jwt(sa, now=1_700_000_000)
    h, c, sig = token.split(".")
    dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    assert json.loads(dec(h))["alg"] == "RS256"
    claims = json.loads(dec(c))
    assert claims["iss"] == sa["client_email"]
    assert claims["scope"] == "https://www.googleapis.com/auth/cloud-platform"
    assert claims["exp"] - claims["iat"] == 3600
    pub.verify(dec(sig), f"{h}.{c}".encode(), padding.PKCS1v15(), hashes.SHA256())


def test_vertex_urls_use_project_from_json() -> None:
    assert providers.vertex_generate_content_url("example-test-project", "gemini-2.5-flash") == (
        "https://us-central1-aiplatform.googleapis.com/v1/projects/example-test-project"
        "/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent"
    )
    assert providers.vertex_openapi_chat_url("example-test-project") == (
        "https://aiplatform.googleapis.com/v1/projects/example-test-project"
        "/locations/global/endpoints/openapi/chat/completions"
    )
    assert providers.vertex_anthropic_raw_predict_url(
        "example-test-project", "claude-sonnet-5-5"
    ) == (
        "https://aiplatform.googleapis.com/v1/projects/example-test-project"
        "/locations/global/publishers/anthropic/models/claude-sonnet-5-5:rawPredict"
    )
    assert providers.vertex_anthropic_raw_predict_url(
        "example-test-project", "claude-sonnet-5-5", location="us-east5"
    ) == (
        "https://us-east5-aiplatform.googleapis.com/v1/projects/example-test-project"
        "/locations/us-east5/publishers/anthropic/models/claude-sonnet-5-5:rawPredict"
    )


def test_gemini_flash_and_pro_prefer_vertex_over_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    sa, _ = _synthetic_sa("another-test-project")
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    monkeypatch.setenv("GEMINI_API_KEY", "studio-key-should-not-be-used")
    seen: list[tuple[str, dict, dict]] = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == sa["token_uri"]:
            assert b"jwt-bearer" in req.data
            return _FakeResp(json.dumps({"access_token": "ya29.fake", "expires_in": 3600}).encode())
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}, json.loads(req.data)))
        return _FakeResp(json.dumps(GEMINI_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out_flash = providers._single_live_call(_ep("google-gemini-flash"), "sys", _prompt(), 1, "t")
    out_pro = providers._single_live_call(_ep("google-gemini-pro"), "sys", _prompt(), 1, "t")
    assert out_flash.status == "ok" and out_flash.output_text == "hi"
    assert out_pro.status == "ok" and out_pro.output_text == "hi"
    assert "gemini-2.5-flash" in seen[0][0] and "us-central1" in seen[0][0]
    assert "gemini-2.5-pro" in seen[1][0] and seen[1][2]["generationConfig"]["maxOutputTokens"] == 2048
    assert seen[0][1]["authorization"] == "Bearer ya29.fake"
    assert "x-goog-api-key" not in seen[0][1]


def test_gemini_call_falls_back_to_ai_studio_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "studio-key")
    seen: list[tuple[str, dict]] = []

    def fake_urlopen(req, timeout=None):
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        return _FakeResp(json.dumps(GEMINI_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_ep("google-gemini-flash"), "sys", _prompt(), 1, "t")
    assert out.status == "ok"
    url, headers = seen[0]
    assert url.startswith("https://generativelanguage.googleapis.com/")
    assert "key=" not in url
    assert headers["x-goog-api-key"] == "studio-key"


def test_vertex_gpt_oss_uses_global_openapi_and_handles_reasoning(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    sa, _ = _synthetic_sa("another-test-project")
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    seen: list[tuple[str, dict, dict]] = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == sa["token_uri"]:
            return _FakeResp(json.dumps({"access_token": "ya29.fake", "expires_in": 3600}).encode())
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}, json.loads(req.data)))
        return _FakeResp(json.dumps(VERTEX_OPENAI_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_ep("vertex-gpt-oss-120b"), "sys", _prompt(), 1, "t")
    assert out.status == "ok" and out.output_text == "hi"
    url, headers, payload = seen[0]
    assert url.endswith("/locations/global/endpoints/openapi/chat/completions")
    assert headers["authorization"] == "Bearer ya29.fake"
    assert payload["model"] == "openai/gpt-oss-120b-maas"
    assert payload["max_tokens"] == 1024

    # Truncated reasoning-only response must not silently collapse to empty string
    truncated_choice = {
        "message": {"role": "assistant", "content": None, "reasoning_content": "step 1"},
        "finish_reason": "length",
    }
    text, finish = providers._extract_openai_message_text(truncated_choice)
    assert text == "[reasoning_only]\nstep 1"
    assert finish == "length"


def test_anthropic_prefers_vertex_with_us_east5_fallback_on_404(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    sa, _ = _synthetic_sa("another-test-project")
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    seen_urls: list[str] = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == sa["token_uri"]:
            return _FakeResp(json.dumps({"access_token": "ya29.fake", "expires_in": 3600}).encode())
        seen_urls.append(req.full_url)
        if "/locations/global/" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        return _FakeResp(json.dumps(CLAUDE_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_ep("anthropic"), "sys", _prompt(), 1, "t")
    assert out.status == "ok" and out.output_text == "hi"
    assert len(seen_urls) == 2
    assert "/locations/global/" in seen_urls[0]
    assert "/locations/us-east5/" in seen_urls[1]


def test_anthropic_falls_back_to_direct_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-ant-key")
    seen: list[tuple[str, dict, dict]] = []

    def fake_urlopen(req, timeout=None):
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}, json.loads(req.data)))
        return _FakeResp(json.dumps(CLAUDE_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_ep("anthropic"), "sys", _prompt(), 1, "t")
    assert out.status == "ok" and out.output_text == "hi"
    url, headers, payload = seen[0]
    assert url == "https://api.anthropic.com/v1/messages"
    assert headers["x-api-key"] == "direct-ant-key"
    assert payload["model"] == "claude-sonnet-5-5"


def test_gemini_without_credentials_records_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    out = providers.call_endpoint(_ep("google-gemini-flash"), "sys", _prompt(), 1, "2026-12-19")
    assert out.status == "missing"


def test_no_hardcoded_project_ids_in_repo() -> None:
    import re

    pat = re.compile(r"projects/([a-z][a-z0-9-]{4,28}[a-z0-9])/")
    allowed = {"example-test-project", "another-test-project"}
    for path in REPO.rglob("*"):
        if path.is_file() and ".git" not in path.parts and path.suffix in {".py", ".yml", ".yaml", ".md", ".json"}:
            for m in pat.finditer(path.read_text(encoding="utf-8", errors="ignore")):
                assert m.group(1) in allowed, f"{path}: {m.group(0)}"


def test_anthropic_payload_omits_sampling_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    # Claude Sonnet 5.5 returns HTTP 400 when "temperature" is set explicitly.
    _clear(monkeypatch)
    sa, _ = _synthetic_sa("another-test-project")
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    seen: list[dict] = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == sa["token_uri"]:
            return _FakeResp(json.dumps({"access_token": "ya29.fake", "expires_in": 3600}).encode())
        seen.append(json.loads(req.data))
        return _FakeResp(json.dumps(CLAUDE_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_ep("anthropic"), "sys", _prompt(), 1, "t")
    assert out.status == "ok"
    assert "temperature" not in seen[0] and "top_p" not in seen[0] and "top_k" not in seen[0]

    _clear(monkeypatch)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "direct-ant-key")
    seen.clear()

    def fake_direct(req, timeout=None):
        seen.append(json.loads(req.data))
        return _FakeResp(json.dumps(CLAUDE_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_direct)
    out = providers._single_live_call(_ep("anthropic"), "sys", _prompt(), 1, "t")
    assert out.status == "ok"
    assert "temperature" not in seen[0]

"""Vertex AI support for the Gemini adapter (offline; no network, synthetic keys only)."""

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
    for v in ("GCP_VERTEX_SA_JSON", "GOOGLE_APPLICATION_CREDENTIALS", "GEMINI_API_KEY", "DRIFT_VERTEX_LOCATION"):
        monkeypatch.delenv(v, raising=False)
    providers._vertex_token_cache.clear()


def _gemini_ep():
    return next(e for e in default_panel() if e.id == "google-gemini")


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


class _FakeResp(io.BytesIO):
    status = 200
    headers: dict = {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_panel_lists_vertex_env_vars() -> None:
    ep = _gemini_ep()
    assert "GCP_VERTEX_SA_JSON" in ep.env_vars
    assert ep.model_id == "gemini-2.5-flash"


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


def test_vertex_url_uses_project_from_json_and_us_central1() -> None:
    url = providers.vertex_generate_content_url("example-test-project", "gemini-2.5-flash")
    assert url == (
        "https://us-central1-aiplatform.googleapis.com/v1/projects/example-test-project"
        "/locations/us-central1/publishers/google/models/gemini-2.5-flash:generateContent"
    )


def test_gemini_call_prefers_vertex_over_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    sa, _ = _synthetic_sa("another-test-project")
    monkeypatch.setenv("GCP_VERTEX_SA_JSON", json.dumps(sa))
    monkeypatch.setenv("GEMINI_API_KEY", "studio-key-should-not-be-used")
    seen: list[tuple[str, dict]] = []

    def fake_urlopen(req, timeout=None):
        if req.full_url == sa["token_uri"]:
            assert b"jwt-bearer" in req.data
            return _FakeResp(json.dumps({"access_token": "ya29.fake", "expires_in": 3600}).encode())
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        return _FakeResp(json.dumps(GEMINI_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_gemini_ep(), "sys", _prompt(), 1, "t")
    assert out.status == "ok" and out.output_text == "hi"
    url, headers = seen[0]
    assert "another-test-project" in url and "us-central1" in url
    assert "key=" not in url
    assert headers["authorization"] == "Bearer ya29.fake"
    assert "x-goog-api-key" not in headers


def test_gemini_call_falls_back_to_ai_studio_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    monkeypatch.setenv("GEMINI_API_KEY", "studio-key")
    seen: list[tuple[str, dict]] = []

    def fake_urlopen(req, timeout=None):
        seen.append((req.full_url, {k.lower(): v for k, v in req.header_items()}))
        return _FakeResp(json.dumps(GEMINI_RESPONSE).encode())

    monkeypatch.setattr(providers.urllib.request, "urlopen", fake_urlopen)
    out = providers._single_live_call(_gemini_ep(), "sys", _prompt(), 1, "t")
    assert out.status == "ok"
    url, headers = seen[0]
    assert url.startswith("https://generativelanguage.googleapis.com/")
    assert "key=" not in url
    assert headers["x-goog-api-key"] == "studio-key"


def test_gemini_without_credentials_records_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear(monkeypatch)
    out = providers.call_endpoint(_gemini_ep(), "sys", _prompt(), 1, "2026-12-19")
    assert out.status == "missing"


def test_no_hardcoded_project_ids_in_repo() -> None:
    import re

    pat = re.compile(r"projects/([a-z][a-z0-9-]{4,28}[a-z0-9])/")
    allowed = {"example-test-project", "another-test-project"}
    for path in REPO.rglob("*"):
        if path.is_file() and ".git" not in path.parts and path.suffix in {".py", ".yml", ".yaml", ".md", ".json"}:
            for m in pat.finditer(path.read_text(encoding="utf-8", errors="ignore")):
                assert m.group(1) in allowed, f"{path}: {m.group(0)}"

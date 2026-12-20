"""HTTP 503 Retry-After / warming_up cold-start retry handling."""

from __future__ import annotations

import datetime as dt
import io
import json
import urllib.error
from email.message import Message

import pytest

from runner import providers
from runner.config import (
    RETRY_AFTER_MAX_ATTEMPTS,
    RETRY_AFTER_MAX_DELAY_SECONDS,
    RETRY_AFTER_TOTAL_WAIT_SECONDS,
    RETRY_BACKOFF_SECONDS,
    WARMING_UP_DEFAULT_WAIT_SECONDS,
    default_panel,
)
from runner.manifest import PromptSpec


def _ep():
    return next(e for e in default_panel() if e.id == "idemcore-gpt-oss-120b")


def _prompt() -> PromptSpec:
    return PromptSpec(
        id="R1",
        category="reasoning",
        prompt="Reply with only the integer.",
        extractor="integer",
        max_tokens=16,
        exclude_from_answer_match=False,
        sha256="0" * 64,
    )


def _ok_outcome(attempt: int) -> providers.CallOutcome:
    return providers.CallOutcome(
        status="ok",
        http_status=200,
        output_text="5",
        output_sha256="abc",
        returned_model="gpt-oss-120b",
        system_fingerprint=None,
        provider_request_id="req-ok",
        finish_reason="stop",
        usage={"input_tokens": 1, "output_tokens": 1},
        http_metadata={"content-type": "application/json"},
        t_sent_utc="2026-12-20T00:00:00.000Z",
        t_received_utc="2026-12-20T00:00:01.000Z",
        attempt=attempt,
        error=None,
    )


def _http_error(
    code: int,
    *,
    body: dict | str | None = None,
    headers: dict[str, str] | None = None,
) -> urllib.error.HTTPError:
    hdrs = Message()
    for key, value in (headers or {}).items():
        hdrs[key] = value
    if isinstance(body, dict):
        payload = json.dumps(body).encode("utf-8")
    elif isinstance(body, str):
        payload = body.encode("utf-8")
    else:
        payload = b""
    return urllib.error.HTTPError(
        "https://example.test/v1/chat/completions",
        code,
        "error",
        hdrs,
        io.BytesIO(payload),
    )


def _warming_up_error(retry_after: str | None = "15") -> urllib.error.HTTPError:
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    return _http_error(
        503,
        body={"error": {"code": "warming_up", "message": "Service Unavailable"}},
        headers=headers,
    )


def test_parse_retry_after_delay_seconds() -> None:
    headers = Message()
    headers["Retry-After"] = "15"
    assert providers.parse_retry_after_seconds(headers) == 15.0


def test_parse_retry_after_http_date() -> None:
    now = dt.datetime(2026, 12, 20, 7, 34, 10, tzinfo=dt.UTC)
    headers = Message()
    headers["Retry-After"] = "Sun, 20 Dec 2026 07:34:25 GMT"
    assert providers.parse_retry_after_seconds(headers, now=now) == 15.0


def test_parse_retry_after_rejects_negative_and_garbage() -> None:
    headers = Message()
    headers["Retry-After"] = "-3"
    assert providers.parse_retry_after_seconds(headers) is None
    headers.replace_header("Retry-After", "soon")
    assert providers.parse_retry_after_seconds(headers) is None


def test_cold_start_wait_honors_retry_after_and_caps() -> None:
    assert providers.cold_start_wait_seconds(15, 0) == 15
    assert providers.cold_start_wait_seconds(90, 0) == RETRY_AFTER_MAX_DELAY_SECONDS
    remaining = providers.cold_start_wait_seconds(30, RETRY_AFTER_TOTAL_WAIT_SECONDS - 10)
    assert remaining == 10
    assert providers.cold_start_wait_seconds(15, RETRY_AFTER_TOTAL_WAIT_SECONDS) is None
    assert providers.cold_start_wait_seconds(None, 0) == WARMING_UP_DEFAULT_WAIT_SECONDS


def test_warming_up_with_retry_after_succeeds_after_cold_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        if calls["n"] < 5:
            raise _warming_up_error("15")
        return _ok_outcome(attempt)

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "ok"
    assert outcome.attempt == 5
    assert outcome.output_text == "5"
    assert sleeps == [15.0, 15.0, 15.0, 15.0]
    assert sum(sleeps) == 60.0
    assert calls["n"] == 5


def test_warming_up_without_retry_after_uses_default_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        if calls["n"] == 1:
            raise _warming_up_error(retry_after=None)
        return _ok_outcome(attempt)

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "ok"
    assert outcome.attempt == 2
    assert sleeps == [float(WARMING_UP_DEFAULT_WAIT_SECONDS)]


def test_persistent_warming_up_fails_within_bounded_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        raise _warming_up_error("15")

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "missing"
    assert outcome.http_status == 503
    assert outcome.error == "http_503"
    assert outcome.http_metadata.get("retry-after") == "15"
    assert calls["n"] <= RETRY_AFTER_MAX_ATTEMPTS
    assert calls["n"] >= 2
    assert sum(sleeps) <= RETRY_AFTER_TOTAL_WAIT_SECONDS
    assert all(wait <= RETRY_AFTER_MAX_DELAY_SECONDS for wait in sleeps)
    # 15 s waits exhaust the 120 s budget before the 16-attempt cap.
    assert calls["n"] == 9
    assert sum(sleeps) == 120.0
    assert outcome.attempt == 9


def test_retry_after_above_single_wait_cap_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        raise _warming_up_error("3600")

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "missing"
    assert sleeps
    assert all(wait == RETRY_AFTER_MAX_DELAY_SECONDS for wait in sleeps)
    assert sum(sleeps) == RETRY_AFTER_TOTAL_WAIT_SECONDS
    assert calls["n"] == 3


def test_generic_503_without_retry_after_keeps_short_retry_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        raise _http_error(503, body={"error": {"code": "unavailable"}})

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "missing"
    assert outcome.http_status == 503
    assert calls["n"] == 1 + len(RETRY_BACKOFF_SECONDS)
    assert sleeps == list(RETRY_BACKOFF_SECONDS)
    assert outcome.attempt == 3


def test_http_429_keeps_short_retry_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        raise _http_error(429, headers={"Retry-After": "30"})

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(_ep(), "sys", _prompt())
    assert outcome.status == "missing"
    assert outcome.http_status == 429
    assert calls["n"] == 3
    assert sleeps == list(RETRY_BACKOFF_SECONDS)


def test_503_retry_after_applies_to_any_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    calls = {"n": 0}
    vertex = next(e for e in default_panel() if e.id == "vertex-gpt-oss-120b")

    def fake_call(ep, system_message, prompt, attempt, t_sent):
        calls["n"] += 1
        if calls["n"] < 4:
            raise _http_error(503, headers={"Retry-After": "10"}, body={"error": "busy"})
        return _ok_outcome(attempt)

    monkeypatch.setattr(providers, "_single_live_call", fake_call)
    monkeypatch.setattr(providers.time, "sleep", lambda seconds: sleeps.append(seconds))

    outcome = providers._execute_with_retries(vertex, "sys", _prompt())
    assert outcome.status == "ok"
    assert outcome.attempt == 4
    assert sleeps == [10.0, 10.0, 10.0]

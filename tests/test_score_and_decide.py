"""Tests for scripts.score_and_decide — Gemma4 → DeepSeek fallback."""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from pydantic import ValidationError

from scripts.score_and_decide import (
    ScoreOutput,
    ScoreValidationError,
    validate_llm_response,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _ollama_ok(response_text: str = '{"signal":"BUY"}') -> httpx.Response:
    """Fake successful Ollama response."""
    return httpx.Response(
        200,
        json={"response": response_text},
        request=httpx.Request("POST", "http://ollama/api/generate"),
    )


def _deepseek_ok(content: str = '{"signal":"BUY"}') -> httpx.Response:
    """Fake successful DeepSeek response."""
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}}]},
        request=httpx.Request("POST", "https://api.deepseek.com/v1/chat/completions"),
    )


def _deepseek_500() -> httpx.Response:
    """Fake DeepSeek 500 error."""
    return httpx.Response(
        500,
        text="Internal Server Error",
        request=httpx.Request("POST", "https://api.deepseek.com/v1/chat/completions"),
    )


def _claude_bridge_ok(text_body: str = '{"signal":"BUY"}') -> httpx.Response:
    """Fake successful claude-p bridge response."""
    return httpx.Response(
        200,
        json={"content": [{"text": text_body}]},
        request=httpx.Request("POST", "http://localhost:3580/v1/messages"),
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_gemma4_returns_within_timeout_sets_provider(monkeypatch):
    """Happy path: Gemma4 answers in time → provider is gemma4, DeepSeek not called."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    deepseek_called = False

    async def mock_post(self, url, **kwargs):
        nonlocal deepseek_called
        if "/api/generate" in url:
            return _ollama_ok()
        deepseek_called = True
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt")

    assert result["llm_provider"] == "gemma4"
    assert not deepseek_called


@pytest.mark.asyncio
async def test_gemma4_timeout_falls_back_to_deepseek(monkeypatch, caplog):
    """Gemma4 hangs past timeout → warning logged, DeepSeek called."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            await asyncio.sleep(5)  # exceed 1s timeout
            return _ollama_ok()
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        import logging

        with caplog.at_level(logging.WARNING):
            from scripts.score_and_decide import score_and_decide

            result = await score_and_decide("test prompt")

    assert result["llm_provider"] == "deepseek"
    assert "falling back to DeepSeek" in caplog.text


@pytest.mark.asyncio
async def test_both_providers_fail_raises_error(monkeypatch):
    """Both Gemma4 (timeout) and DeepSeek (500) fail → RuntimeError."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            await asyncio.sleep(5)
            return _ollama_ok()
        resp = _deepseek_500()
        resp.raise_for_status()  # will raise
        return resp  # pragma: no cover

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        with pytest.raises(RuntimeError, match="Both Gemma4 and DeepSeek failed"):
            await score_and_decide("test prompt")


@pytest.mark.asyncio
async def test_deepseek_api_key_loaded_from_env(monkeypatch):
    """DEEPSEEK_API_KEY from env appears in Authorization header."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-secret-key-123")

    captured_headers: dict = {}

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            await asyncio.sleep(5)
            return _ollama_ok()
        captured_headers.update(kwargs.get("headers", {}))
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        await score_and_decide("test prompt")

    assert captured_headers["Authorization"] == "Bearer sk-secret-key-123"


@pytest.mark.asyncio
async def test_deepseek_api_url_defaults_and_overridable(monkeypatch):
    """Without DEEPSEEK_API_URL → default; with override → uses override."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.delenv("DEEPSEEK_API_URL", raising=False)

    captured_urls: list[str] = []

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            await asyncio.sleep(5)
            return _ollama_ok()
        captured_urls.append(url)
        return _deepseek_ok()

    # Default URL
    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        await score_and_decide("test prompt")

    assert "https://api.deepseek.com/v1/chat/completions" in captured_urls[0]

    # Override URL
    captured_urls.clear()
    monkeypatch.setenv("DEEPSEEK_API_URL", "https://custom.deepseek.example/v2")

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        await score_and_decide("test prompt")

    assert "https://custom.deepseek.example/v2/chat/completions" in captured_urls[0]


@pytest.mark.asyncio
async def test_timeout_configurable_via_env(monkeypatch):
    """LLM_TIMEOUT_SECONDS=1 with 2s Ollama delay → fallback triggers."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            await asyncio.sleep(2)  # exceeds 1s
            return _ollama_ok()
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt")

    assert result["llm_provider"] == "deepseek"


@pytest.mark.asyncio
async def test_llm_provider_persisted_to_db_raw_inputs(monkeypatch):
    """llm_provider written to raw_inputs JSONB via DB session."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            return _ollama_ok()
        return _deepseek_ok()

    mock_session = AsyncMock()
    mock_session.execute = AsyncMock()
    mock_session.commit = AsyncMock()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide(
            "test prompt", db_session=mock_session, run_id=42
        )

    assert result["llm_provider"] == "gemma4"
    mock_session.execute.assert_called_once()
    call_args = mock_session.execute.call_args
    params = call_args[0][1]
    assert json.loads(params["patch"]) == {"llm_provider": "gemma4"}
    assert params["run_id"] == 42
    mock_session.commit.assert_called_once()


# ---------------------------------------------------------------------------
# ScoreOutput / validate_llm_response tests
# ---------------------------------------------------------------------------

_VALID_SCORE_JSON = json.dumps(
    {
        "fundamentals": 0.8,
        "news_sentiment": 0.6,
        "sector_momentum": 0.7,
        "technicals": 0.5,
        "risk": 0.3,
        "decision": "BUY",
        "rationale": "Strong fundamentals",
        "key_risks": ["market downturn"],
        "key_catalysts": ["earnings beat"],
    }
)


def test_score_output_rejects_float_above_one():
    """ScoreOutput(fundamentals=1.5, ...) raises ValidationError."""
    with pytest.raises(ValidationError):
        ScoreOutput(
            fundamentals=1.5,
            news_sentiment=0.5,
            sector_momentum=0.5,
            technicals=0.5,
            risk=0.5,
            decision="BUY",
            rationale="test",
            key_risks=["r"],
            key_catalysts=["c"],
        )


@pytest.mark.asyncio
async def test_validate_llm_response_valid_json():
    """Valid JSON → returns ScoreOutput with correct field values."""
    result = await validate_llm_response(_VALID_SCORE_JSON)
    assert isinstance(result, ScoreOutput)
    assert result.fundamentals == 0.8
    assert result.decision == "BUY"
    assert result.key_risks == ["market downturn"]


@pytest.mark.asyncio
async def test_validate_llm_response_invalid_then_valid():
    """1st invalid, 2nd valid → returns ScoreOutput."""

    async def mock_retry(prompt: str) -> str:
        return _VALID_SCORE_JSON

    result = await validate_llm_response(
        "not valid json", retry_llm=mock_retry
    )
    assert isinstance(result, ScoreOutput)
    assert result.fundamentals == 0.8


@pytest.mark.asyncio
async def test_validate_llm_response_double_invalid():
    """Both attempts invalid → raises ScoreValidationError."""

    async def mock_retry(prompt: str) -> str:
        return "still not valid"

    with pytest.raises(ScoreValidationError) as exc_info:
        await validate_llm_response("bad json", retry_llm=mock_retry)

    assert exc_info.value.first_response == "bad json"
    assert exc_info.value.second_response == "still not valid"


# ---------------------------------------------------------------------------
# claude-p bridge / strategy routing tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_large_cap_routes_to_claude_bridge(monkeypatch):
    """strategy='large-cap' → bridge called, Gemma4 NOT called."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    ollama_called = False

    async def mock_post(self, url, **kwargs):
        nonlocal ollama_called
        if "/api/generate" in url:
            ollama_called = True
            return _ollama_ok()
        if "/v1/messages" in url:
            return _claude_bridge_ok()
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt", strategy="large-cap")

    assert result["llm_provider"] == "claude-p"
    assert not ollama_called


@pytest.mark.asyncio
async def test_large_cap_bridge_unavailable_falls_back_to_deepseek(
    monkeypatch, caplog
):
    """Bridge raises ConnectError → DeepSeek fallback activates."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/v1/messages" in url:
            raise httpx.ConnectError("Connection refused")
        if "/chat/completions" in url:
            return _deepseek_ok()
        return _ollama_ok()

    import logging

    with (
        patch.object(httpx.AsyncClient, "post", new=mock_post),
        caplog.at_level(logging.WARNING),
    ):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt", strategy="large-cap")

    assert result["llm_provider"] == "deepseek"
    assert "falling back to DeepSeek" in caplog.text


@pytest.mark.asyncio
async def test_large_cap_bridge_timeout_falls_back_to_deepseek(monkeypatch):
    """Bridge raises TimeoutException → DeepSeek fallback activates."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    async def mock_post(self, url, **kwargs):
        if "/v1/messages" in url:
            raise httpx.TimeoutException("read timed out")
        if "/chat/completions" in url:
            return _deepseek_ok()
        return _ollama_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt", strategy="large-cap")

    assert result["llm_provider"] == "deepseek"


@pytest.mark.asyncio
async def test_default_strategy_skips_bridge(monkeypatch):
    """strategy='small-cap' → Gemma4 called, bridge NOT called."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    bridge_called = False

    async def mock_post(self, url, **kwargs):
        nonlocal bridge_called
        if "/v1/messages" in url:
            bridge_called = True
            return _claude_bridge_ok()
        if "/api/generate" in url:
            return _ollama_ok()
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        result = await score_and_decide("test prompt", strategy="small-cap")

    assert result["llm_provider"] == "gemma4"
    assert not bridge_called


@pytest.mark.asyncio
async def test_claude_bridge_url_env_respected(monkeypatch):
    """CLAUDE_BRIDGE_URL env var is used for the bridge POST."""
    monkeypatch.setenv("CLAUDE_BRIDGE_URL", "http://custom:9999")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")

    captured_urls: list[str] = []

    async def mock_post(self, url, **kwargs):
        captured_urls.append(url)
        if "/v1/messages" in url:
            return _claude_bridge_ok()
        if "/api/generate" in url:
            return _ollama_ok()
        return _deepseek_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide

        await score_and_decide("test prompt", strategy="large-cap")

    bridge_urls = [u for u in captured_urls if "/v1/messages" in u]
    assert bridge_urls
    assert bridge_urls[0].startswith("http://custom:9999/v1/messages")

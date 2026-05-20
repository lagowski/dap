"""Tests for scripts.score_and_decide — Ollama-only, no external API fallback."""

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
    return httpx.Response(
        200,
        json={"response": response_text},
        request=httpx.Request("POST", "http://ollama/api/generate"),
    )


def _ollama_500() -> httpx.Response:
    return httpx.Response(
        500,
        text="Internal Server Error",
        request=httpx.Request("POST", "http://ollama/api/generate"),
    )


# ---------------------------------------------------------------------------
# score_and_decide tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ollama_happy_path(monkeypatch):
    """Ollama answers → provider is model name, result returned."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")

    async def mock_post(self, url, **kwargs):
        return _ollama_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        result = await score_and_decide("test prompt")

    assert result["llm_provider"] == "qwen2.5"


@pytest.mark.asyncio
async def test_ollama_timeout_raises_runtime_error(monkeypatch):
    """Ollama hangs past timeout → RuntimeError, no fallback."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")

    async def mock_post(self, url, **kwargs):
        await asyncio.sleep(5)
        return _ollama_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        with pytest.raises(RuntimeError, match="Ollama timeout"):
            await score_and_decide("test prompt")


@pytest.mark.asyncio
async def test_ollama_error_raises_runtime_error(monkeypatch):
    """Ollama returns 500 → RuntimeError raised."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")

    async def mock_post(self, url, **kwargs):
        resp = _ollama_500()
        resp.raise_for_status()
        return resp

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        with pytest.raises(RuntimeError, match="Ollama call failed"):
            await score_and_decide("test prompt")


@pytest.mark.asyncio
async def test_timeout_configurable_via_env(monkeypatch):
    """LLM_TIMEOUT_SECONDS=1 with 2s Ollama delay → RuntimeError."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "1")

    async def mock_post(self, url, **kwargs):
        await asyncio.sleep(2)
        return _ollama_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        with pytest.raises(RuntimeError, match="Ollama timeout"):
            await score_and_decide("test prompt")


@pytest.mark.asyncio
async def test_large_cap_uses_ollama(monkeypatch):
    """strategy='large-cap' → Ollama called (no bridge, no external API)."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")

    async def mock_post(self, url, **kwargs):
        assert "/api/generate" in url, f"unexpected URL: {url}"
        return _ollama_ok()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        result = await score_and_decide("test prompt", strategy="large-cap")

    assert "llm_provider" in result


@pytest.mark.asyncio
async def test_llm_provider_persisted_to_db(monkeypatch):
    """llm_provider written to raw_inputs JSONB via DB session."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen2.5:3b")

    async def mock_post(self, url, **kwargs):
        return _ollama_ok()

    mock_session = AsyncMock()
    mock_session.execute = AsyncMock()
    mock_session.commit = AsyncMock()

    with patch.object(httpx.AsyncClient, "post", new=mock_post):
        from scripts.score_and_decide import score_and_decide
        result = await score_and_decide("test prompt", db_session=mock_session, run_id=42)

    assert result["llm_provider"] == "qwen2.5"
    mock_session.execute.assert_called_once()
    params = mock_session.execute.call_args[0][1]
    assert json.loads(params["patch"]) == {"llm_provider": "qwen2.5"}
    assert params["run_id"] == 42
    mock_session.commit.assert_called_once()


# ---------------------------------------------------------------------------
# ScoreOutput / validate_llm_response tests
# ---------------------------------------------------------------------------

_VALID_SCORE_JSON = json.dumps({
    "fundamentals": 0.8,
    "news_sentiment": 0.6,
    "sector_momentum": 0.7,
    "technicals": 0.5,
    "risk": 0.3,
    "decision": "BUY",
    "rationale": "Strong fundamentals",
    "key_risks": ["market downturn"],
    "key_catalysts": ["earnings beat"],
})


def test_score_output_rejects_float_above_one():
    with pytest.raises(ValidationError):
        ScoreOutput(
            fundamentals=1.5, news_sentiment=0.5, sector_momentum=0.5,
            technicals=0.5, risk=0.5, decision="BUY", rationale="test",
            key_risks=["r"], key_catalysts=["c"],
        )


@pytest.mark.asyncio
async def test_validate_llm_response_valid_json():
    result = await validate_llm_response(_VALID_SCORE_JSON)
    assert isinstance(result, ScoreOutput)
    assert result.fundamentals == 0.8
    assert result.decision == "BUY"
    assert result.key_risks == ["market downturn"]


@pytest.mark.asyncio
async def test_validate_llm_response_invalid_then_valid():
    async def mock_retry(prompt: str) -> str:
        return _VALID_SCORE_JSON

    result = await validate_llm_response("not valid json", retry_llm=mock_retry)
    assert isinstance(result, ScoreOutput)
    assert result.fundamentals == 0.8


@pytest.mark.asyncio
async def test_validate_llm_response_double_invalid():
    async def mock_retry(prompt: str) -> str:
        return "still not valid"

    with pytest.raises(ScoreValidationError) as exc_info:
        await validate_llm_response("bad json", retry_llm=mock_retry)

    assert exc_info.value.first_response == "bad json"
    assert exc_info.value.second_response == "still not valid"

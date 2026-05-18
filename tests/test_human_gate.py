"""Tests for Telegram human gate — format, notify, approve/reject, research wiring."""

from __future__ import annotations

import json
import logging
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest


# ---------------------------------------------------------------------------
# Shared test data
# ---------------------------------------------------------------------------

_SCORE_DATA = {
    "decision": "BUY",
    "score": 0.71,
    "confidence": "HIGH",
    "rationale": "Revenue growth +23% YoY. RSI 58 — not overbought.",
    "fundamentals": {"score": 0.75},
    "technicals": {"score": 0.65},
    "news": {"score": 0.68},
    "sector": {"score": 0.72},
    "risk": {"score": 0.78},
}

_RUN_ID = "a3f9b2c4-dead-beef-cafe-123456789abc"

_LLM_BUY_RESPONSE = json.dumps({
    "decision": "BUY",
    "fundamentals": 0.78,
    "news_sentiment": 0.78,
    "sector_momentum": 0.78,
    "technicals": 0.78,
    "risk": 0.78,
    "rationale": "Strong fundamentals",
})
_LLM_PASS_RESPONSE = json.dumps({
    "decision": "PASS",
    "fundamentals": 0.32,
    "news_sentiment": 0.32,
    "sector_momentum": 0.32,
    "technicals": 0.32,
    "risk": 0.32,
    "rationale": "Weak outlook",
})


# ---------------------------------------------------------------------------
# format_human_gate_message tests
# ---------------------------------------------------------------------------


def test_format_human_gate_message_includes_ascii_bars_for_all_dimensions():
    """Message contains 5 dimension names with ASCII bar representations."""
    from cfd.telegram import format_human_gate_message

    msg = format_human_gate_message(_RUN_ID, "SOFI", _SCORE_DATA)

    for dim in ["Fundamentals", "News sentiment", "Sector", "Technicals", "Risk (inv)"]:
        assert dim in msg, f"Missing dimension: {dim}"

    # Each dimension line should have bar characters
    bar_chars = ("\u2588", "\u2591")
    dim_lines = [line for line in msg.split("\n") if "\U0001f4ca" in line]
    assert len(dim_lines) == 5
    for line in dim_lines:
        assert any(c in line for c in bar_chars)


def test_format_human_gate_message_contains_approve_reject_commands():
    """Message includes /approve_{short_id} and /reject_{short_id}."""
    from cfd.telegram import format_human_gate_message

    msg = format_human_gate_message(_RUN_ID, "SOFI", _SCORE_DATA)

    short_id = _RUN_ID[:6]
    assert f"/approve_{short_id}" in msg
    assert f"/reject_{short_id}" in msg


def test_format_human_gate_message_includes_symbol_and_decision():
    """Message header shows symbol, decision, score, and confidence."""
    from cfd.telegram import format_human_gate_message

    msg = format_human_gate_message(_RUN_ID, "SOFI", _SCORE_DATA)

    assert "SOFI" in msg
    assert "BUY" in msg
    assert "0.71" in msg
    assert "HIGH" in msg


# ---------------------------------------------------------------------------
# notify_human_gate tests
# ---------------------------------------------------------------------------


async def test_notify_human_gate_posts_to_telegram_send_message(monkeypatch):
    """notify_human_gate POSTs to Telegram with /approve and /reject in text."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token-gate")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "1365612379")

    posted_url = None
    posted_json = None

    async def _mock_post(self, url, **kwargs):
        nonlocal posted_url, posted_json
        posted_url = url
        posted_json = kwargs.get("json")
        return MagicMock(status_code=200, raise_for_status=lambda: None)

    with patch.object(httpx.AsyncClient, "post", new=_mock_post):
        from cfd.telegram import notify_human_gate

        await notify_human_gate(_RUN_ID, "SOFI", _SCORE_DATA)

    assert "test-token-gate" in posted_url
    assert posted_json["chat_id"] == "1365612379"
    assert f"/approve_{_RUN_ID[:6]}" in posted_json["text"]
    assert f"/reject_{_RUN_ID[:6]}" in posted_json["text"]


async def test_notify_human_gate_reads_token_and_chat_id_from_env(monkeypatch, caplog):
    """With env vars unset, no HTTP call is made and warning is logged."""
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)

    post_called = False

    async def _should_not_call(self, url, **kwargs):
        nonlocal post_called
        post_called = True
        return MagicMock(status_code=200, raise_for_status=lambda: None)

    with caplog.at_level(logging.WARNING):
        with patch.object(httpx.AsyncClient, "post", new=_should_not_call):
            from cfd.telegram import notify_human_gate

            await notify_human_gate(_RUN_ID, "SOFI", _SCORE_DATA)

    assert post_called is False
    assert "not set" in caplog.text


# ---------------------------------------------------------------------------
# process_approval / bot handler tests
# ---------------------------------------------------------------------------


async def test_approve_command_sets_approved_true_and_timestamp():
    """process_approval with approved=True sets approved=True and approved_at."""
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 1
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    from cfd.bot import process_approval

    reply = await process_approval(
        "a3f9b2", approved=True, approved_by="daniel", _get_conn=lambda: mock_conn
    )

    assert "Approved" in reply
    assert "daniel" in reply

    call_args = mock_cursor.execute.call_args[0]
    assert call_args[1][0] is True  # approved
    assert call_args[1][1] is not None  # approved_at
    assert call_args[1][2] == "daniel"  # approved_by


async def test_reject_command_sets_approved_false():
    """process_approval with approved=False sets approved=False."""
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 1
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    from cfd.bot import process_approval

    reply = await process_approval(
        "a3f9b2", approved=False, approved_by="daniel", _get_conn=lambda: mock_conn
    )

    assert "Rejected" in reply

    call_args = mock_cursor.execute.call_args[0]
    assert call_args[1][0] is False  # approved


async def test_unknown_run_id_returns_not_found_error():
    """Unknown run_id prefix returns 'Run not found' message."""
    mock_cursor = MagicMock()
    mock_cursor.rowcount = 0
    mock_conn = MagicMock()
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    from cfd.bot import process_approval

    reply = await process_approval(
        "nonexistent", approved=True, approved_by="daniel", _get_conn=lambda: mock_conn
    )

    assert "Run not found" in reply


# ---------------------------------------------------------------------------
# research.py integration tests
# ---------------------------------------------------------------------------


_FUNDAMENTALS = {"symbol": "SOFI", "price": 10.5, "pe_ratio": 25.3, "sector": "Financial Services", "eps": 1.5}
_TECHNICALS = {"symbol": "SOFI", "rsi_14": 58.2, "macd_signal": "bullish"}
_NEWS = [{"headline": "SOFI beats earnings", "sentiment": 0.8}]
_SENTIMENT = {"symbol": "SOFI", "score": 0.65, "window_days": 30}
_SECTOR = {"symbol": "SOFI", "sector_etf": "XLF", "etf_return_30d": 0.02, "relative_strength": 0.05}


@pytest.fixture()
def _patch_research_env(monkeypatch):
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("FETCH_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")


@pytest.fixture()
def mock_all_fetches():
    with patch("scripts.fetch_fundamentals.fetch_fundamentals", return_value=_FUNDAMENTALS) as f1, \
         patch("scripts.fetch_technicals.fetch_technicals", return_value=_TECHNICALS) as f2, \
         patch("scripts.fetch_news.fetch_news", return_value=_NEWS) as f3, \
         patch("scripts.fetch_news_sentiment.fetch_news_sentiment", return_value=_SENTIMENT) as f4, \
         patch("scripts.fetch_sector.fetch_sector", return_value=_SECTOR) as f5:
        yield {"fundamentals": f1, "technicals": f2, "news": f3, "sentiment": f4, "sector": f5}


@pytest.fixture()
def mock_ollama_buy():
    async def _mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            return httpx.Response(
                200,
                json={"response": _LLM_BUY_RESPONSE},
                request=httpx.Request("POST", url),
            )
        raise RuntimeError(f"Unexpected URL: {url}")

    return patch.object(httpx.AsyncClient, "post", new=_mock_post)


@pytest.fixture()
def mock_ollama_pass():
    async def _mock_post(self, url, **kwargs):
        if "/api/generate" in url:
            return httpx.Response(
                200,
                json={"response": _LLM_PASS_RESPONSE},
                request=httpx.Request("POST", url),
            )
        raise RuntimeError(f"Unexpected URL: {url}")

    return patch.object(httpx.AsyncClient, "post", new=_mock_post)


@pytest.fixture()
def mock_db_write():
    with patch("scripts.write_report.insert_research_run") as mock:
        yield mock


async def test_research_run_calls_notify_human_gate_on_buy_decision(
    _patch_research_env, mock_all_fetches, mock_ollama_buy, mock_db_write
):
    """BUY decision triggers notify_human_gate with correct run_id."""
    gate_mock = AsyncMock()

    with mock_ollama_buy:
        with patch("cfd.telegram.notify_human_gate", gate_mock):
            from cfd.research import run

            result = await run("SOFI", strategy="small-cap")

    assert result["decision"] == "BUY"
    gate_mock.assert_awaited_once()
    call_args = gate_mock.call_args
    assert call_args[0][0] == result["run_id"]  # run_id
    assert call_args[0][1] == "SOFI"  # symbol


async def test_research_run_skips_notify_on_pass_decision(
    _patch_research_env, mock_all_fetches, mock_ollama_pass, mock_db_write
):
    """PASS decision does NOT trigger notify_human_gate."""
    gate_mock = AsyncMock()

    with mock_ollama_pass:
        with patch("cfd.telegram.notify_human_gate", gate_mock):
            from cfd.research import run

            result = await run("SOFI", strategy="small-cap")

    assert result["decision"] == "PASS"
    gate_mock.assert_not_awaited()

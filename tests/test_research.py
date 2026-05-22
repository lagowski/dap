"""Tests for cfd.research — single-symbol research orchestrator."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest


# ---------------------------------------------------------------------------
# Mock data
# ---------------------------------------------------------------------------

_FUNDAMENTALS = {"symbol": "SOFI", "price": 10.5, "pe_ratio": 25.3, "sector": "Financial Services", "eps": 1.5}
_TECHNICALS = {"symbol": "SOFI", "rsi_14": 58.2, "macd_signal": 0.15}
_NEWS = [{"headline": "SOFI beats earnings", "sentiment": 0.8}]
_SENTIMENT = {"symbol": "SOFI", "score": 0.65, "window_days": 30}
_SECTOR = {"symbol": "SOFI", "sector_etf": "XLF", "etf_return_30d": 0.02, "relative_strength": 0.05}
_YAHOO_NEWS = [{"headline": "Yahoo: SOFI surges", "source": "Yahoo Finance",
                "datetime_utc": "2026-05-20T00:00:00+00:00", "url": "https://example.com"}]
_ANALYST_ACTIONS = [{"firm": "Goldman", "action": "Upgrade", "rating": "Buy",
                     "price_target": "$15", "date": "2026-05-15"}]
_MACRO_CALENDAR = [{"event": "FOMC", "date": "May 20", "impact": "high"}]
_MARKETWATCH_NEWS = [{"headline": "Markets rally on earnings", "source": "MarketWatch",
                      "datetime_utc": "2026-05-20T14:30:00Z", "url": "https://marketwatch.com/story"}]

_LLM_BUY_RESPONSE = json.dumps({
    "decision": "BUY",
    "fundamentals": 0.78,
    "news_sentiment": 0.78,
    "sector_momentum": 0.78,
    "technicals": 0.78,
    "risk": 0.78,
    "rationale": "Strong fundamentals",
})


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _patch_env(monkeypatch):
    """Set required env vars for all tests."""
    monkeypatch.setenv("LLM_TIMEOUT_SECONDS", "5")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-test")
    monkeypatch.setenv("FETCH_TIMEOUT_SECONDS", "10")
    monkeypatch.setenv("DATABASE_URL", "postgresql://test:test@localhost/test")


@pytest.fixture()
def mock_all_fetches():
    """Patch all 5 fetch functions to return mock data."""
    with patch("scripts.fetch_fundamentals.fetch_fundamentals", return_value=_FUNDAMENTALS) as f1, \
         patch("scripts.fetch_technicals.fetch_technicals", return_value=_TECHNICALS) as f2, \
         patch("scripts.fetch_news.fetch_news", return_value=_NEWS) as f3, \
         patch("scripts.fetch_news_sentiment.fetch_news_sentiment", return_value=_SENTIMENT) as f4, \
         patch("scripts.fetch_sector.fetch_sector", return_value=_SECTOR) as f5, \
         patch("scripts.fetch_yahoo_news.fetch_yahoo_news", return_value=_YAHOO_NEWS) as f6, \
         patch("scripts.fetch_analyst_actions.fetch_analyst_actions", return_value=_ANALYST_ACTIONS) as f7, \
         patch("scripts.fetch_macro_calendar.fetch_macro_calendar", return_value=_MACRO_CALENDAR) as f8, \
         patch("scripts.fetch_marketwatch_news.fetch_marketwatch_news", return_value=_MARKETWATCH_NEWS) as f9:
        yield {
            "fundamentals": f1, "technicals": f2, "news": f3, "sentiment": f4,
            "sector": f5, "yahoo_news": f6, "analyst_actions": f7,
            "macro_calendar": f8, "marketwatch_news": f9,
        }


@pytest.fixture()
def mock_ollama_ok():
    """Patch httpx to return a successful Ollama response."""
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
def mock_claude_p_ok():
    """Patch httpx to return a successful claude-p bridge response."""
    async def _mock_post(self, url, **kwargs):
        if "/v1/messages" in url:
            return httpx.Response(
                200,
                json={"content": [{"text": _LLM_BUY_RESPONSE}]},
                request=httpx.Request("POST", url),
            )
        raise RuntimeError(f"Unexpected URL: {url}")

    return patch.object(httpx.AsyncClient, "post", new=_mock_post)


@pytest.fixture()
def mock_db_write():
    """Patch DB write to be a no-op."""
    with patch("scripts.write_report.insert_research_run") as mock:
        yield mock


# ---------------------------------------------------------------------------
# Tests — concurrency
# ---------------------------------------------------------------------------


async def test_run_calls_all_fetches_concurrently(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """All fetches (including new sources) are dispatched via asyncio.gather."""
    with mock_ollama_ok:
        from cfd.research import run

        result = await run("SOFI", strategy="small-cap")

    assert result["symbol"] == "SOFI"
    # All symbol-based fetches were called with the symbol
    for name in ("fundamentals", "technicals", "news", "sentiment", "sector",
                 "yahoo_news", "analyst_actions", "marketwatch_news"):
        mock_all_fetches[name].assert_called_once_with("SOFI")
    # macro_calendar takes no arguments
    mock_all_fetches["macro_calendar"].assert_called_once_with()


async def test_research_gather_includes_yahoo_news(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """Yahoo news fetcher is called during research."""
    with mock_ollama_ok:
        from cfd.research import run
        await run("SOFI", strategy="small-cap")
    mock_all_fetches["yahoo_news"].assert_called_once()


async def test_research_gather_includes_analyst_actions(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """Analyst actions fetcher is called during research."""
    with mock_ollama_ok:
        from cfd.research import run
        await run("SOFI", strategy="small-cap")
    mock_all_fetches["analyst_actions"].assert_called_once()


async def test_research_gather_includes_macro_calendar(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """Macro calendar fetcher is called during research."""
    with mock_ollama_ok:
        from cfd.research import run
        await run("SOFI", strategy="small-cap")
    mock_all_fetches["macro_calendar"].assert_called_once()


async def test_research_gather_includes_marketwatch_news(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """MarketWatch news fetcher is called during research (9th lane)."""
    with mock_ollama_ok:
        from cfd.research import run
        await run("SOFI", strategy="small-cap")
    mock_all_fetches["marketwatch_news"].assert_called_once_with("SOFI")


async def test_marketwatch_news_merged_into_news(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """MarketWatch results are merged into raw_inputs['news'] alongside Yahoo news."""
    with mock_ollama_ok:
        from cfd.research import run
        result = await run("SOFI", strategy="small-cap")
    news = result["raw_inputs"]["news"]
    headlines = [n.get("headline", "") for n in news]
    assert "Markets rally on earnings" in headlines


# ---------------------------------------------------------------------------
# Tests — happy path
# ---------------------------------------------------------------------------


async def test_run_returns_buy_decision_for_valid_symbol(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """End-to-end happy path returns BUY decision."""
    with mock_ollama_ok:
        from cfd.research import run

        result = await run("SOFI", strategy="small-cap")

    assert result["decision"] == "BUY"
    assert result["symbol"] == "SOFI"
    assert result["score"] == 0.78
    assert result["run_id"]


# ---------------------------------------------------------------------------
# Tests — partial failure
# ---------------------------------------------------------------------------


async def test_partial_fetch_failure_logs_warning_and_scores_remaining(
    mock_all_fetches, mock_ollama_ok, mock_db_write, caplog
):
    """One fetch raises → orchestrator logs warning and still produces a score."""
    mock_all_fetches["technicals"].side_effect = Exception("Connection timeout")

    import logging

    with caplog.at_level(logging.WARNING):
        with mock_ollama_ok:
            from cfd.research import run

            result = await run("SOFI", strategy="small-cap")

    assert result["decision"] == "BUY"
    assert "technicals" not in result["raw_inputs"]
    assert "Fetch technicals failed" in caplog.text


# ---------------------------------------------------------------------------
# Tests — CLI entry point
# ---------------------------------------------------------------------------


def test_cli_entry_point_exits_0_on_success(mock_all_fetches, mock_ollama_ok, mock_db_write):
    """python -m cfd.research SOFI --strategy small-cap exits 0."""
    async def _fake_run(symbol, strategy="small-cap"):
        return {
            "run_id": "test-123",
            "symbol": symbol,
            "strategy": strategy,
            "decision": "BUY",
            "score": 0.78,
            "raw_inputs": {},
            "llm_provider": "gemma4",
        }

    with patch("cfd.research.run", side_effect=_fake_run):
        from cfd.__main__ import main

        with patch("sys.argv", ["cfd", "SOFI", "--strategy", "small-cap"]):
            exit_code = main()

    assert exit_code == 0


def test_cli_entry_point_exits_1_on_unrecoverable_error():
    """All providers fail → exit 1."""
    async def _fail_run(symbol, strategy="small-cap"):
        raise RuntimeError("All fetches failed")

    with patch("cfd.research.run", side_effect=_fail_run):
        from cfd.__main__ import main

        with patch("sys.argv", ["cfd", "SOFI", "--strategy", "small-cap"]):
            exit_code = main()

    assert exit_code == 1


# ---------------------------------------------------------------------------
# Tests — DB write
# ---------------------------------------------------------------------------


async def test_run_writes_row_to_cfd_research_runs_with_raw_inputs(
    mock_all_fetches, mock_ollama_ok, mock_db_write
):
    """DB session receives INSERT with raw_inputs JSONB snapshot."""
    with mock_ollama_ok:
        from cfd.research import run

        result = await run("SOFI", strategy="small-cap")

    mock_db_write.assert_called_once()
    call_kwargs = mock_db_write.call_args[1]
    assert call_kwargs["run_id"] == result["run_id"]
    data = call_kwargs["data"]
    assert data["symbol"] == "SOFI"
    assert data["strategy"] == "small-cap"


# ---------------------------------------------------------------------------
# Tests — large-cap claude-p routing
# ---------------------------------------------------------------------------


async def test_large_cap_strategy_uses_claude_p_bridge(mock_all_fetches, mock_claude_p_ok, mock_db_write):
    """strategy='large-cap' routes LLM call through claude-p bridge."""
    with mock_claude_p_ok:
        from cfd.research import run

        result = await run("NVDA", strategy="large-cap")

    assert result["llm_provider"] == "claude-p"
    assert result["decision"] == "BUY"


# ---------------------------------------------------------------------------
# Tests — no real network
# ---------------------------------------------------------------------------


async def test_all_http_calls_are_mocked_no_real_network(mock_all_fetches, mock_db_write):
    """Integration guard: un-mocked HTTP calls raise."""
    async def _raise_on_any_request(self, url, **kwargs):
        raise RuntimeError(f"Un-mocked HTTP call to {url}")

    with patch.object(httpx.AsyncClient, "post", new=_raise_on_any_request):
        with patch.object(httpx.AsyncClient, "get", new=_raise_on_any_request):
            from cfd.research import run

            with pytest.raises(RuntimeError, match="Both Gemma4 and DeepSeek failed|Un-mocked"):
                await run("SOFI", strategy="small-cap")


# ---------------------------------------------------------------------------
# Tests — fetch_sector
# ---------------------------------------------------------------------------


async def test_fetch_sector_returns_sector_etf_data():
    """fetch_sector returns dict with expected keys."""
    mock_info = {"sector": "Financial Services"}
    mock_hist = MagicMock()
    mock_hist.empty = False
    mock_hist.__getitem__ = lambda self, key: MagicMock(
        iloc=MagicMock(__getitem__=lambda s, i: 100.0 if i == 0 else 102.0)
    )

    with patch("scripts.fetch_sector.yfinance.Ticker") as MockTicker:
        ticker_instance = MagicMock()
        ticker_instance.info = mock_info
        ticker_instance.history.return_value = mock_hist
        MockTicker.return_value = ticker_instance

        from scripts.fetch_sector import fetch_sector

        result = fetch_sector("SOFI")

    assert result["symbol"] == "SOFI"
    assert result["sector_etf"] == "XLF"
    assert "etf_return_30d" in result
    assert "relative_strength" in result

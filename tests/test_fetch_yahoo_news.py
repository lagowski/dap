"""Tests for scripts/fetch_yahoo_news.py — Yahoo Finance news fetcher."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from scripts.fetch_yahoo_news import fetch_yahoo_news, main, parse_args


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

SAMPLE_YAHOO_ARTICLE = {
    "title": "SOFI Q1 earnings beat expectations",
    "publisher": "Yahoo Finance",
    "providerPublishTime": 1715900000,
    "link": "https://finance.yahoo.com/article1",
}


def _make_yahoo_articles(n: int) -> list[dict]:
    return [
        {**SAMPLE_YAHOO_ARTICLE, "title": f"Yahoo Headline {i}"}
        for i in range(n)
    ]


# ---------------------------------------------------------------------------
# Schema & cap tests
# ---------------------------------------------------------------------------


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_fetch_yahoo_news_returns_list_with_required_keys(mock_ticker_cls):
    ticker = MagicMock()
    ticker.news = _make_yahoo_articles(3)
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("SOFI")
    assert isinstance(result, list)
    assert len(result) == 3
    for article in result:
        assert set(article.keys()) == {"headline", "source", "datetime_utc", "url"}


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_fetch_yahoo_news_caps_at_five_articles(mock_ticker_cls):
    ticker = MagicMock()
    ticker.news = _make_yahoo_articles(20)
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("SOFI")
    assert len(result) <= 5


# ---------------------------------------------------------------------------
# Empty response
# ---------------------------------------------------------------------------


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_fetch_yahoo_news_empty_ticker_returns_empty_list(mock_ticker_cls):
    ticker = MagicMock()
    ticker.news = []
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("XXXX")
    assert result == []


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_fetch_yahoo_news_none_news_returns_empty_list(mock_ticker_cls):
    ticker = MagicMock()
    ticker.news = None
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("XXXX")
    assert result == []


# ---------------------------------------------------------------------------
# JSON serialisable
# ---------------------------------------------------------------------------


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_fetch_yahoo_news_output_is_json_serializable(mock_ticker_cls):
    ticker = MagicMock()
    ticker.news = _make_yahoo_articles(3)
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("SOFI")
    serialized = json.dumps(result)
    assert isinstance(serialized, str)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_accepts_symbol_argument():
    symbol = parse_args(["SOFI"])
    assert symbol == "SOFI"

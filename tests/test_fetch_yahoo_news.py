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
    "id": "abc-123",
    "content": {
        "title": "SOFI Q1 earnings beat expectations",
        "pubDate": "2026-05-19T11:09:06Z",
        "provider": {"displayName": "Yahoo Finance"},
        "canonicalUrl": {"url": "https://finance.yahoo.com/article1"},
    },
}


def _make_yahoo_articles(n: int) -> list[dict]:
    return [
        {
            "id": f"id-{i}",
            "content": {
                "title": f"Yahoo Headline {i}",
                "pubDate": "2026-05-19T11:09:06Z",
                "provider": {"displayName": "Yahoo Finance"},
                "canonicalUrl": {"url": f"https://finance.yahoo.com/article{i}"},
            },
        }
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


# ---------------------------------------------------------------------------
# Epoch guard — AC2: no 1970-01-01 timestamps
# ---------------------------------------------------------------------------


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_no_epoch_dates_in_output(mock_ticker_cls):
    """Articles must never have 1970-01-01 epoch fallback dates (AC2)."""
    ticker = MagicMock()
    # Legacy flat item with providerPublishTime=0 should produce empty date
    ticker.news = [
        {"title": "Legacy article", "publisher": "Test", "providerPublishTime": 0, "link": ""},
    ]
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("TEST")
    for article in result:
        assert "1970-01-01" not in article["datetime_utc"]


@patch("scripts.fetch_yahoo_news.yfinance.Ticker")
def test_nested_content_extraction(mock_ticker_cls):
    """New nested format extracts title, pubDate, provider, canonicalUrl correctly."""
    ticker = MagicMock()
    ticker.news = [SAMPLE_YAHOO_ARTICLE]
    mock_ticker_cls.return_value = ticker

    result = fetch_yahoo_news("SOFI")
    assert len(result) == 1
    art = result[0]
    assert art["headline"] == "SOFI Q1 earnings beat expectations"
    assert art["source"] == "Yahoo Finance"
    assert art["datetime_utc"] == "2026-05-19T11:09:06Z"
    assert art["url"] == "https://finance.yahoo.com/article1"

"""Tests for scripts/fetch_marketwatch_news.py — MarketWatch RSS fetcher."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from scripts.fetch_marketwatch_news import fetch_marketwatch_news, parse_args


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

SAMPLE_FEED = {
    "entries": [
        {
            "title": "Markets rally on strong earnings",
            "published": "2026-05-20T14:30:00Z",
            "link": "https://www.marketwatch.com/story/markets-rally",
        },
        {
            "title": "Fed signals caution on rate cuts",
            "published": "2026-05-20T12:00:00Z",
            "link": "https://www.marketwatch.com/story/fed-signals",
        },
        {
            "title": "Tech stocks lead gains",
            "published": "2026-05-20T10:00:00Z",
            "link": "https://www.marketwatch.com/story/tech-stocks",
        },
    ],
}


def _make_feed(n: int) -> dict:
    return {
        "entries": [
            {
                "title": f"Headline {i}",
                "published": "2026-05-20T10:00:00Z",
                "link": f"https://www.marketwatch.com/story/{i}",
            }
            for i in range(n)
        ],
    }


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------


@patch("scripts.fetch_marketwatch_news.feedparser.parse", return_value=SAMPLE_FEED)
def test_returns_list_with_required_keys(mock_parse):
    result = fetch_marketwatch_news("SOFI")
    assert isinstance(result, list)
    assert len(result) == 3
    for article in result:
        assert set(article.keys()) == {"headline", "source", "datetime_utc", "url"}
        assert article["source"] == "MarketWatch"


@patch("scripts.fetch_marketwatch_news.feedparser.parse", return_value=_make_feed(20))
def test_caps_at_max_articles(mock_parse):
    result = fetch_marketwatch_news("SOFI", max_articles=10)
    assert len(result) <= 10


# ---------------------------------------------------------------------------
# Empty / error handling
# ---------------------------------------------------------------------------


@patch("scripts.fetch_marketwatch_news.feedparser.parse", return_value={"entries": []})
def test_empty_feed_returns_empty_list(mock_parse):
    result = fetch_marketwatch_news("SOFI")
    assert result == []


@patch("scripts.fetch_marketwatch_news.feedparser.parse", side_effect=Exception("Network error"))
def test_network_error_returns_empty_list(mock_parse):
    result = fetch_marketwatch_news("SOFI")
    assert result == []


@patch("scripts.fetch_marketwatch_news.feedparser.parse", return_value={})
def test_missing_entries_returns_empty_list(mock_parse):
    result = fetch_marketwatch_news("SOFI")
    assert result == []


# ---------------------------------------------------------------------------
# JSON serialisable
# ---------------------------------------------------------------------------


@patch("scripts.fetch_marketwatch_news.feedparser.parse", return_value=SAMPLE_FEED)
def test_output_is_json_serializable(mock_parse):
    result = fetch_marketwatch_news("SOFI")
    serialized = json.dumps(result)
    assert isinstance(serialized, str)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_accepts_optional_symbol():
    symbol = parse_args(["SOFI"])
    assert symbol == "SOFI"


def test_cli_no_symbol_returns_none():
    symbol = parse_args([])
    assert symbol is None

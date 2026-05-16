"""Tests for scripts/fetch_news.py — Finnhub company-news fetcher."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from scripts.fetch_news import fetch_news, main, parse_args

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

SAMPLE_ARTICLE = {
    "category": "company",
    "datetime": 1715900000,
    "headline": "SOFI reports strong Q1",
    "id": 1001,
    "image": "",
    "related": "SOFI",
    "source": "MarketWatch",
    "summary": "...",
    "url": "https://example.com/article1",
}


def _make_articles(n: int) -> list[dict]:
    """Return *n* Finnhub-style article dicts with unique ids."""
    return [
        {**SAMPLE_ARTICLE, "id": 1000 + i, "headline": f"Headline {i}"}
        for i in range(n)
    ]


def _mock_response(
    status_code: int = 200,
    json_data: list | dict | None = None,
    headers: dict[str, str] | None = None,
) -> MagicMock:
    """Build a mock httpx.Response."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else []
    resp.headers = headers or {}
    resp.raise_for_status = MagicMock()
    return resp


# ---------------------------------------------------------------------------
# Schema & cap tests
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_returns_list_of_article_dicts(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=_make_articles(10))
    result = main("SOFI", api_key="test-key")

    assert isinstance(result, list)
    assert len(result) <= 5
    for article in result:
        assert set(article.keys()) == {"headline", "source", "datetime_utc", "url"}


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_caps_at_five_articles(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=_make_articles(20))
    result = fetch_news("SOFI", api_key="test-key")
    assert len(result) == 5


# ---------------------------------------------------------------------------
# Empty response
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_empty_response_returns_empty_list(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=[])
    result = main("SOFI", api_key="test-key")
    assert result == []


# ---------------------------------------------------------------------------
# API key errors
# ---------------------------------------------------------------------------


def test_fetch_news_missing_api_key_raises_error() -> None:
    with patch.dict("os.environ", {}, clear=True), \
         patch("scripts.fetch_news.load_dotenv"):
        with pytest.raises(ValueError, match="FINNHUB_API_KEY"):
            main("SOFI")


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_invalid_api_key_raises_on_401(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(status_code=401)
    with pytest.raises(ValueError, match="invalid"):
        main("SOFI", api_key="bad-key")


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_403_raises_error(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(status_code=403)
    with pytest.raises(ValueError, match="403"):
        main("SOFI", api_key="bad-key")


# ---------------------------------------------------------------------------
# Timestamp format
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_datetime_is_iso8601_utc(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=_make_articles(2))
    result = fetch_news("SOFI", api_key="test-key")
    for article in result:
        dt = datetime.fromisoformat(article["datetime_utc"])
        assert dt.tzinfo is not None
        assert dt.utcoffset() == timedelta(0)


# ---------------------------------------------------------------------------
# Date range
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_date_range_is_last_7_days(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=[])
    fetch_news("SOFI", api_key="test-key")

    mock_get.assert_called_once()
    call_kwargs = mock_get.call_args
    params = call_kwargs.kwargs.get("params") or call_kwargs[1].get("params", {})

    today = datetime.now(tz=timezone.utc).date()
    assert params["to"] == today.isoformat()
    assert params["from"] == (today - timedelta(days=7)).isoformat()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_accepts_symbol_argument() -> None:
    symbol = parse_args(["SOFI"])
    assert symbol == "SOFI"


# ---------------------------------------------------------------------------
# JSON serialisable
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_output_is_json_serializable(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(json_data=_make_articles(3))
    result = main("SOFI", api_key="test-key")
    serialized = json.dumps(result)
    assert isinstance(serialized, str)


# ---------------------------------------------------------------------------
# Rate-limit (429) handling
# ---------------------------------------------------------------------------


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_429_retry_after_header_handling(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(
        status_code=429,
        headers={"Retry-After": "2"},
    )
    with pytest.raises(RuntimeError, match="rate limit"):
        fetch_news("SOFI", api_key="test-key")


@patch("scripts.fetch_news.httpx.get")
def test_fetch_news_429_without_retry_after(mock_get: MagicMock) -> None:
    mock_get.return_value = _mock_response(status_code=429)
    with pytest.raises(RuntimeError, match="429"):
        fetch_news("SOFI", api_key="test-key")

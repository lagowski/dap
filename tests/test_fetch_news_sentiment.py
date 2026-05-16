"""Tests for scripts/fetch_news_sentiment.py — httpx client for news-sentiment API."""

from __future__ import annotations

import json
from unittest.mock import patch

import httpx
import pytest

from scripts.fetch_news_sentiment import fetch_news_sentiment, parse_args


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_fetch_news_sentiment_happy_path_returns_structured_dict():
    payload = {"symbol": "SOFI", "score": 0.68, "window_days": 7, "articles": 12}
    mock_resp = httpx.Response(200, json=payload, request=httpx.Request("GET", "http://test"))

    with patch("scripts.fetch_news_sentiment.httpx.get", return_value=mock_resp):
        result = fetch_news_sentiment("SOFI", base_url="http://test")

    assert result == payload
    assert isinstance(result["score"], float)
    assert 0.0 <= result["score"] <= 1.0
    assert result["window_days"] == 7
    assert result["articles"] > 0


# ---------------------------------------------------------------------------
# No-data edge case
# ---------------------------------------------------------------------------

def test_fetch_news_sentiment_no_data_returns_null_score():
    payload = {"symbol": "XYZ", "score": None, "window_days": 7, "articles": 0}
    mock_resp = httpx.Response(200, json=payload, request=httpx.Request("GET", "http://test"))

    with patch("scripts.fetch_news_sentiment.httpx.get", return_value=mock_resp):
        result = fetch_news_sentiment("XYZ", base_url="http://test")

    assert result["score"] is None
    assert result["articles"] == 0


# ---------------------------------------------------------------------------
# HTTP error
# ---------------------------------------------------------------------------

def test_fetch_news_sentiment_http_error_raises():
    mock_resp = httpx.Response(500, request=httpx.Request("GET", "http://test"))

    with patch("scripts.fetch_news_sentiment.httpx.get", return_value=mock_resp):
        with pytest.raises(httpx.HTTPStatusError):
            fetch_news_sentiment("SOFI", base_url="http://test")


# ---------------------------------------------------------------------------
# Env-var for base URL
# ---------------------------------------------------------------------------

def test_fetch_news_sentiment_uses_env_var_for_base_url():
    payload = {"symbol": "SOFI", "score": 0.5, "window_days": 7, "articles": 3}
    mock_resp = httpx.Response(200, json=payload, request=httpx.Request("GET", "http://custom:9999"))

    with patch.dict("os.environ", {"NEWS_SENTIMENT_URL": "http://custom:9999"}):
        with patch("scripts.fetch_news_sentiment.httpx.get", return_value=mock_resp) as mock_get:
            fetch_news_sentiment("SOFI")

    called_url = mock_get.call_args[0][0]
    assert called_url.startswith("http://custom:9999/api/sentiment/SOFI")


# ---------------------------------------------------------------------------
# CLI argument parsing
# ---------------------------------------------------------------------------

def test_cli_accepts_symbol_argument():
    assert parse_args(["SOFI"]) == "SOFI"


# ---------------------------------------------------------------------------
# JSON serializable (including None score)
# ---------------------------------------------------------------------------

def test_output_is_json_serializable():
    payload = {"symbol": "XYZ", "score": None, "window_days": 7, "articles": 0}
    mock_resp = httpx.Response(200, json=payload, request=httpx.Request("GET", "http://test"))

    with patch("scripts.fetch_news_sentiment.httpx.get", return_value=mock_resp):
        result = fetch_news_sentiment("XYZ", base_url="http://test")

    serialized = json.dumps(result)
    assert isinstance(serialized, str)

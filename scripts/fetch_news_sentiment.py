"""Fetch rolling sentiment score from the news-sentiment container API."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

import httpx

DEFAULT_BASE_URL = "http://localhost:8000"


def fetch_news_sentiment(
    symbol: str,
    base_url: str | None = None,
) -> dict[str, Any]:
    """Call GET /api/sentiment/{symbol} on the news-sentiment service.

    Returns a dict with keys: symbol, score, window_days, articles.
    ``score`` is a float 0.0–1.0 or None when no data exists.
    Raises ``httpx.HTTPStatusError`` on non-2xx responses.
    """
    if base_url is None:
        base_url = os.environ.get("NEWS_SENTIMENT_URL", DEFAULT_BASE_URL)

    url = f"{base_url}/api/sentiment/{symbol.upper()}"
    response = httpx.get(url, timeout=5.0)
    response.raise_for_status()

    data: dict[str, Any] = response.json()
    return data


def parse_args(argv: list[str] | None = None) -> str:
    """Parse CLI arguments and return the stock symbol."""
    parser = argparse.ArgumentParser(
        description="Fetch rolling sentiment score for a symbol"
    )
    parser.add_argument("symbol", help="Stock ticker symbol (e.g. SOFI)")
    args = parser.parse_args(argv)
    return args.symbol


def main(symbol: str | None = None, base_url: str | None = None) -> dict[str, Any]:
    """Entry point: fetch sentiment for *symbol* and return structured dict."""
    if symbol is None:
        symbol = parse_args()
    return fetch_news_sentiment(symbol, base_url=base_url)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except httpx.HTTPStatusError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

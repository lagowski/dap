"""Fetch recent company news headlines from Finnhub for a given stock symbol."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
from dotenv import load_dotenv


def get_api_key() -> str:
    """Load FINNHUB_API_KEY from environment / .env file."""
    load_dotenv()
    key = os.environ.get("FINNHUB_API_KEY", "")
    if not key:
        raise ValueError(
            "FINNHUB_API_KEY is not set. "
            "Add it to your .env file or export it as an environment variable."
        )
    return key


def fetch_news(symbol: str, api_key: str | None = None) -> list[dict[str, Any]]:
    """Fetch up to 5 most recent news articles for *symbol* from Finnhub.

    Returns a list of dicts with keys: headline, source, datetime_utc, url.
    Raises ``ValueError`` on missing/invalid API key and ``httpx.HTTPStatusError``
    on unexpected HTTP errors.
    """
    if api_key is None:
        api_key = get_api_key()

    today = datetime.now(tz=timezone.utc).date()
    from_date = today - timedelta(days=7)

    url = "https://finnhub.io/api/v1/company-news"
    params: dict[str, str] = {
        "symbol": symbol.upper(),
        "from": from_date.isoformat(),
        "to": today.isoformat(),
        "token": api_key,
    }

    response = httpx.get(url, params=params, timeout=5.0)

    if response.status_code in (401, 403):
        raise ValueError(
            f"Finnhub API returned {response.status_code}: "
            "API key is missing or invalid. Check your FINNHUB_API_KEY."
        )

    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After")
        msg = "Finnhub rate limit exceeded (429)."
        if retry_after is not None:
            msg += f" Retry after {retry_after} seconds."
        raise RuntimeError(msg)

    response.raise_for_status()

    articles: list[dict[str, Any]] = response.json()
    if not articles:
        return []

    results: list[dict[str, Any]] = []
    for article in articles[:5]:
        ts = article.get("datetime", 0)
        dt_utc = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
        results.append(
            {
                "headline": article.get("headline", ""),
                "source": article.get("source", ""),
                "datetime_utc": dt_utc,
                "url": article.get("url", ""),
            }
        )

    return results


def parse_args(argv: list[str] | None = None) -> str:
    """Parse CLI arguments and return the stock symbol."""
    parser = argparse.ArgumentParser(description="Fetch recent Finnhub news for a symbol")
    parser.add_argument("symbol", help="Stock ticker symbol (e.g. SOFI)")
    args = parser.parse_args(argv)
    return args.symbol


def main(symbol: str | None = None, api_key: str | None = None) -> list[dict[str, Any]]:
    """Entry point: fetch news for *symbol* and return structured list."""
    if symbol is None:
        symbol = parse_args()
    return fetch_news(symbol, api_key=api_key)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

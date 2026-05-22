"""Fetch recent news headlines from Yahoo Finance via yfinance."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from typing import Any

import yfinance


def fetch_yahoo_news(symbol: str, max_articles: int = 5) -> list[dict[str, Any]]:
    """Fetch up to *max_articles* recent news for *symbol* from Yahoo Finance.

    Returns a list of dicts with keys: headline, source, datetime_utc, url.
    """
    ticker = yfinance.Ticker(symbol.upper())
    raw_news = ticker.news or []

    results: list[dict[str, Any]] = []
    for item in raw_news[:max_articles]:
        # yfinance now returns a nested structure:
        #   {"id": "...", "content": {"title": "...", "pubDate": "2026-05-19T...",
        #    "provider": {"displayName": "..."}, "canonicalUrl": {"url": "..."}}}
        # Fall back to the legacy flat keys for older yfinance versions.
        content = item.get("content")
        if content and isinstance(content, dict):
            headline = content.get("title", "")
            provider = content.get("provider") or {}
            source = provider.get("displayName", "Yahoo Finance")
            dt_utc = content.get("pubDate", "")
            canon = content.get("canonicalUrl") or {}
            url = canon.get("url", "")
        else:
            ts = item.get("providerPublishTime", 0)
            dt_utc = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
            headline = item.get("title", "")
            source = item.get("publisher", "Yahoo Finance")
            url = item.get("link", "")

        # Guard against epoch fallback producing 1970-01-01 dates
        if dt_utc and dt_utc.startswith("1970-01-01"):
            dt_utc = ""

        results.append({
            "headline": headline,
            "source": source,
            "datetime_utc": dt_utc,
            "url": url,
        })

    return results


def parse_args(argv: list[str] | None = None) -> str:
    parser = argparse.ArgumentParser(description="Fetch Yahoo Finance news for a symbol")
    parser.add_argument("symbol", help="Stock ticker symbol (e.g. SOFI)")
    args = parser.parse_args(argv)
    return args.symbol


def main(symbol: str | None = None) -> list[dict[str, Any]]:
    if symbol is None:
        symbol = parse_args()
    return fetch_yahoo_news(symbol)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

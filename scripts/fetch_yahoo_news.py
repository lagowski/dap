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
        # yfinance changed response format: content is now nested under item["content"]
        # New: {"id": "...", "content": {"title": "...", "pubDate": "2026-05-19T11:09:06Z",
        #        "provider": {"displayName": "..."}, "canonicalUrl": {"url": "..."}}}
        # Old (pre-2026): {"title": "...", "providerPublishTime": 1234, "publisher": "...", "link": "..."}
        content = item.get("content") or item  # fall back to flat format if no "content" key
        pub_date = content.get("pubDate") or ""
        if pub_date:
            try:
                dt_utc = datetime.fromisoformat(pub_date.replace("Z", "+00:00")).isoformat()
            except ValueError:
                dt_utc = pub_date
        else:
            ts = item.get("providerPublishTime", 0)
            dt_utc = datetime.fromtimestamp(ts, tz=timezone.utc).isoformat() if ts else ""

        provider = content.get("provider") or {}
        canonical = content.get("canonicalUrl") or {}
        results.append({
            "headline": content.get("title", ""),
            "source": provider.get("displayName") or item.get("publisher", "Yahoo Finance"),
            "datetime_utc": dt_utc,
            "url": canonical.get("url") or item.get("link", ""),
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

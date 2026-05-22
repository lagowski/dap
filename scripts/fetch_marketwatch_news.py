"""Fetch recent news headlines from MarketWatch RSS feed."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import feedparser

MARKETWATCH_RSS_URL = "https://feeds.marketwatch.com/marketwatch/topstories/"


def fetch_marketwatch_news(symbol: str | None = None, max_articles: int = 10) -> list[dict[str, Any]]:
    """Fetch up to *max_articles* recent headlines from MarketWatch RSS.

    The RSS feed is a global top-stories feed (not per-symbol), so
    *symbol* is accepted for API consistency but not used for filtering.

    Returns a list of dicts with keys: headline, source, datetime_utc, url.
    """
    try:
        feed = feedparser.parse(MARKETWATCH_RSS_URL)
    except Exception:
        return []

    if not feed or not feed.get("entries"):
        return []

    results: list[dict[str, Any]] = []
    for entry in feed["entries"][:max_articles]:
        published = entry.get("published", "")
        results.append({
            "headline": entry.get("title", ""),
            "source": "MarketWatch",
            "datetime_utc": published,
            "url": entry.get("link", ""),
        })

    return results


def parse_args(argv: list[str] | None = None) -> str | None:
    parser = argparse.ArgumentParser(description="Fetch MarketWatch top stories RSS")
    parser.add_argument("symbol", nargs="?", default=None,
                        help="Stock ticker (optional, feed is global)")
    args = parser.parse_args(argv)
    return args.symbol


def main(symbol: str | None = None) -> list[dict[str, Any]]:
    if symbol is None:
        symbol = parse_args()
    return fetch_marketwatch_news(symbol)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

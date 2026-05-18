"""Fetch rolling sentiment score from the news-sentiment PostgreSQL data.

news-sentiment has no HTTP API — it is a background monitor that writes processed
Reddit posts and world events directly to the ai_model PostgreSQL database.

This script queries:
  1. reddit_posts (symbol_sentiments JSONB or symbols TEXT[]) — social buzz
  2. market_events (tags ARRAY, title) — curated world events for sector context

Returns a dict compatible with the original HTTP API contract so callers need
no changes: {"symbol": ..., "score": 0.0-1.0, "window_days": 7, "articles": N}
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from typing import Any

import psycopg
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

WINDOW_DAYS = int(os.getenv("NEWS_SENTIMENT_WINDOW_DAYS", "7"))
MIN_POSTS   = int(os.getenv("NEWS_SENTIMENT_MIN_POSTS", "1"))


def _sentiment_from_reddit(
    conn: psycopg.Connection,
    symbol: str,
    window_days: int,
) -> tuple[float | None, int]:
    """Return (avg_sentiment, post_count) from reddit_posts for *symbol*."""
    with conn.cursor() as cur:
        # Try symbol_sentiments JSONB first (richer data)
        cur.execute(
            """SELECT
                 AVG((symbol_sentiments->>%s)::FLOAT),
                 COUNT(*)
               FROM reddit_posts
               WHERE fetched_at > NOW() - INTERVAL '%s days'
                 AND symbol_sentiments ? %s""",
            (symbol, window_days, symbol),
        )
        row = cur.fetchone()
        if row and row[1] and row[1] >= MIN_POSTS:
            return row[0], int(row[1])

        # Fall back: symbol in symbols TEXT[] with aggregate sentiment_score
        cur.execute(
            """SELECT AVG(sentiment_score), COUNT(*)
               FROM reddit_posts
               WHERE fetched_at > NOW() - INTERVAL '%s days'
                 AND %s = ANY(symbols)
                 AND sentiment_score IS NOT NULL""",
            (window_days, symbol),
        )
        row = cur.fetchone()
        if row and row[1] and row[1] >= MIN_POSTS:
            return row[0], int(row[1])

    return None, 0


def _sentiment_from_market_events(
    conn: psycopg.Connection,
    symbol: str,
    window_days: int,
) -> tuple[float | None, int]:
    """Return (avg_sentiment, event_count) from market_events mentioning symbol."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT AVG(impact_score), COUNT(*)
               FROM market_events
               WHERE created_at > NOW() - INTERVAL '%s days'
                 AND (
                   title ILIKE '%%' || %s || '%%'
                   OR raw_text ILIKE '%%' || %s || '%%'
                   OR %s = ANY(tags)
                 )
                 AND impact_score IS NOT NULL""",
            (window_days, symbol, symbol, symbol),
        )
        row = cur.fetchone()
        if row and row[1]:
            return row[0], int(row[1])
    return None, 0


def fetch_news_sentiment(
    symbol: str,
    database_url: str | None = None,
    window_days: int = WINDOW_DAYS,
) -> dict[str, Any]:
    """Return rolling sentiment for *symbol* from the ai_model PostgreSQL DB.

    Score normalisation:
      - reddit/market_events scores are typically -1.0 to +1.0
      - We map to 0.0–1.0: score_0to1 = (raw + 1) / 2
    """
    dsn = database_url or os.getenv("DATABASE_URL", "")
    if not dsn:
        logger.warning("DATABASE_URL not set — skipping news sentiment for %s", symbol)
        return {"symbol": symbol, "score": None, "window_days": window_days, "articles": 0, "source": "none"}

    sym = symbol.upper()
    try:
        with psycopg.connect(dsn) as conn:
            reddit_score, reddit_count = _sentiment_from_reddit(conn, sym, window_days)
            event_score, event_count   = _sentiment_from_market_events(conn, sym, window_days)
    except Exception as exc:
        logger.warning("DB sentiment query failed for %s: %s", sym, exc)
        return {"symbol": sym, "score": None, "window_days": window_days, "articles": 0, "source": "db_error"}

    total_count = reddit_count + event_count

    if total_count == 0:
        return {"symbol": sym, "score": None, "window_days": window_days, "articles": 0, "source": "no_data"}

    # Weighted average — reddit weight 0.7, market_events 0.3
    raw_scores = []
    if reddit_score is not None:
        raw_scores.extend([reddit_score * 0.7] * reddit_count)
    if event_score is not None:
        raw_scores.extend([event_score * 0.3] * event_count)

    raw_avg = sum(raw_scores) / len(raw_scores) if raw_scores else 0.0

    # Normalise to 0.0–1.0 (raw range is typically -1 to +1)
    normalised = max(0.0, min(1.0, (raw_avg + 1.0) / 2.0))

    return {
        "symbol": sym,
        "score": round(normalised, 4),
        "window_days": window_days,
        "articles": total_count,
        "source": "postgresql",
        "breakdown": {
            "reddit_posts": reddit_count,
            "reddit_score_raw": round(reddit_score, 4) if reddit_score is not None else None,
            "market_events": event_count,
            "event_score_raw": round(event_score, 4) if event_score is not None else None,
        },
    }


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Fetch rolling sentiment from PostgreSQL")
    parser.add_argument("symbol", help="Stock ticker (e.g. SOFI)")
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    args = parser.parse_args()
    result = fetch_news_sentiment(args.symbol, window_days=args.days)
    print(json.dumps(result, indent=2))

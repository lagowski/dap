"""Fetch rolling sentiment score from the news-sentiment PostgreSQL data.

news-sentiment confirmed (2026-05-18): equity tickers are NOT extracted into
symbol_sentiments — that column only holds forex/crypto. WSB posts ARE scraped
but the classifier discards equity tickers as 'unknown'.

Self-serve approach: regex-scan reddit_posts.title/body and news_articles.title
for our symbol using PostgreSQL word-boundary operator (\\m...\\M). Use the
per-post sentiment_score (-1 to +1) that Gemini already computed.

Source priority:
  1. reddit_posts  — title/body word-boundary match, weight 0.6
  2. news_articles — title word-boundary match, weight 0.3
  3. market_events — title/raw_text/tags match, weight 0.1 (sector proxy)

Returns: {"symbol", "score" 0-1, "window_days", "articles", "source", "breakdown"}
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from typing import Any

import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

WINDOW_DAYS = int(os.getenv("NEWS_SENTIMENT_WINDOW_DAYS", "7"))
MIN_SIGNALS = int(os.getenv("NEWS_SENTIMENT_MIN_SIGNALS", "1"))

# Source weights — must sum to 1.0
_W_REDDIT = 0.60
_W_NEWS   = 0.30
_W_EVENTS = 0.10


def _reddit_sentiment(
    cur: psycopg.Cursor,
    symbol: str,
    window_days: int,
) -> tuple[float | None, int]:
    """Regex word-boundary scan of reddit_posts title + body."""
    pattern = f"\\m{symbol}\\M"
    cur.execute(
        """SELECT AVG(sentiment_score), COUNT(*)
           FROM reddit_posts
           WHERE fetched_at > NOW() - (%s || ' days')::INTERVAL
             AND sentiment_score IS NOT NULL
             AND (title ~* %s OR COALESCE(body, '') ~* %s)""",
        (str(window_days), pattern, pattern),
    )
    row = cur.fetchone()
    if row and row[1] and int(row[1]) >= MIN_SIGNALS:
        return float(row[0]), int(row[1])
    return None, 0


def _news_sentiment(
    cur: psycopg.Cursor,
    symbol: str,
    window_days: int,
) -> tuple[float | None, int]:
    """Word-boundary scan of news_articles.title."""
    pattern = f"\\m{symbol}\\M"
    try:
        cur.execute(
            """SELECT AVG(sentiment_score), COUNT(*)
               FROM news_articles
               WHERE published_at > NOW() - (%s || ' days')::INTERVAL
                 AND sentiment_score IS NOT NULL
                 AND title ~* %s""",
            (str(window_days), pattern),
        )
        row = cur.fetchone()
        if row and row[1] and int(row[1]) >= MIN_SIGNALS:
            return float(row[0]), int(row[1])
    except Exception as exc:
        logger.debug("news_articles query failed for %s: %s", symbol, exc)
    return None, 0


def _market_event_sentiment(
    cur: psycopg.Cursor,
    symbol: str,
    window_days: int,
) -> tuple[float | None, int]:
    """Sector/macro proxy from market_events (impact_score already 0-1)."""
    try:
        cur.execute(
            """SELECT AVG(impact_score), COUNT(*)
               FROM market_events
               WHERE created_at > NOW() - (%s || ' days')::INTERVAL
                 AND impact_score IS NOT NULL
                 AND (
                   title ILIKE '%%' || %s || '%%'
                   OR raw_text ILIKE '%%' || %s || '%%'
                   OR %s = ANY(tags)
                 )""",
            (str(window_days), symbol, symbol, symbol),
        )
        row = cur.fetchone()
        if row and row[1]:
            return float(row[0]), int(row[1])
    except Exception as exc:
        logger.debug("market_events query failed for %s: %s", symbol, exc)
    return None, 0


def parse_args(argv: list[str] | None = None) -> str:
    """Parse CLI args and return the symbol string."""
    parser = argparse.ArgumentParser(description="Fetch rolling sentiment from news-sentiment API")
    parser.add_argument("symbol", help="Stock ticker (e.g. SOFI)")
    return parser.parse_args(argv).symbol


def fetch_news_sentiment(
    symbol: str,
    base_url: str | None = None,
    database_url: str | None = None,
    window_days: int = WINDOW_DAYS,
) -> dict[str, Any]:
    """Return rolling sentiment for *symbol* using self-serve regex extraction.

    Normalisation: raw scores are -1.0 to +1.0 (reddit/news) or 0-1 (market_events).
    Reddit/news mapped via (raw + 1) / 2. Market events used as-is.

    When *base_url* or the NEWS_SENTIMENT_URL env var is set the function calls
    the news-sentiment HTTP API instead of querying the database directly.
    """
    api_url = base_url or os.getenv("NEWS_SENTIMENT_URL", "")
    if api_url:
        resp = httpx.get(f"{api_url}/api/sentiment/{symbol}", timeout=30.0)
        resp.raise_for_status()
        return resp.json()

    dsn = database_url or os.getenv("DATABASE_URL", "")
    if not dsn:
        logger.warning("DATABASE_URL not set — skipping news sentiment for %s", symbol)
        return {"symbol": symbol, "score": None, "window_days": window_days, "articles": 0, "source": "none"}

    sym = symbol.upper()
    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor() as cur:
                r_score, r_count = _reddit_sentiment(cur, sym, window_days)
                n_score, n_count = _news_sentiment(cur, sym, window_days)
                e_score, e_count = _market_event_sentiment(cur, sym, window_days)
    except Exception as exc:
        logger.warning("DB sentiment query failed for %s: %s", sym, exc)
        return {"symbol": sym, "score": None, "window_days": window_days, "articles": 0, "source": "db_error"}

    total = r_count + n_count + e_count
    if total == 0:
        return {"symbol": sym, "score": None, "window_days": window_days, "articles": 0, "source": "no_data"}

    # Normalise each source to 0-1
    r_norm = (r_score + 1.0) / 2.0 if r_score is not None else None
    n_norm = (n_score + 1.0) / 2.0 if n_score is not None else None
    e_norm = e_score                 if e_score is not None else None  # already 0-1

    # Weighted blend — only include sources that have data
    weighted_sum = 0.0
    weight_total = 0.0
    if r_norm is not None:
        weighted_sum += r_norm * _W_REDDIT
        weight_total += _W_REDDIT
    if n_norm is not None:
        weighted_sum += n_norm * _W_NEWS
        weight_total += _W_NEWS
    if e_norm is not None:
        weighted_sum += e_norm * _W_EVENTS
        weight_total += _W_EVENTS

    final = weighted_sum / weight_total if weight_total > 0 else 0.5
    final = max(0.0, min(1.0, final))

    return {
        "symbol": sym,
        "score": round(final, 4),
        "window_days": window_days,
        "articles": total,
        "source": "self_serve_regex",
        "breakdown": {
            "reddit_posts":   r_count,
            "reddit_score":   round(r_norm, 4) if r_norm is not None else None,
            "news_articles":  n_count,
            "news_score":     round(n_norm, 4) if n_norm is not None else None,
            "market_events":  e_count,
            "event_score":    round(e_norm, 4) if e_norm is not None else None,
        },
    }


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Fetch rolling sentiment from PostgreSQL")
    parser.add_argument("symbol", help="Stock ticker (e.g. SOFI)")
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    args = parser.parse_args()
    result = fetch_news_sentiment(args.symbol, window_days=args.days)
    print(json.dumps(result, indent=2))

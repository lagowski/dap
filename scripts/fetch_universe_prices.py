"""fetch_universe_prices.py — daily price snapshot for all cfd_universe symbols.

Runs at 05:00 UTC Mon-Fri. Captures closing price for every active symbol so
we have a historical price baseline to validate research predictions later.

Also normalises news articles from today's cfd_research_runs into cfd_news_items
so source precision can be computed once outcomes accumulate (30/60/90 days).
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import date
from typing import Any

import psycopg
import yfinance as yf
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "")
BATCH_SIZE   = int(os.getenv("PRICE_BATCH_SIZE", "50"))
BATCH_SLEEP  = float(os.getenv("PRICE_BATCH_SLEEP", "1.0"))


# ---------------------------------------------------------------------------
# Price snapshot
# ---------------------------------------------------------------------------

def fetch_price(symbol: str) -> float | None:
    try:
        info = yf.Ticker(symbol).info
        return info.get("currentPrice") or info.get("regularMarketPrice")
    except Exception:
        return None


async def snapshot_prices(conn: psycopg.Connection) -> int:
    """Fetch and upsert today's price for all active universe symbols."""
    today = date.today()

    # Load symbols not yet snapshotted today
    with conn.cursor() as cur:
        cur.execute(
            """SELECT u.symbol
               FROM cfd_universe u
               LEFT JOIN cfd_price_snapshots s
                 ON s.symbol = u.symbol AND s.snapshot_date = %s
               WHERE u.active = TRUE AND s.symbol IS NULL
               ORDER BY u.symbol""",
            (today,),
        )
        symbols = [r[0] for r in cur.fetchall()]

    logger.info("Snapshotting prices for %d symbols", len(symbols))
    written = 0

    for i in range(0, len(symbols), BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        prices = await asyncio.gather(
            *[asyncio.to_thread(fetch_price, s) for s in batch]
        )

        with conn.cursor() as cur:
            for sym, price in zip(batch, prices):
                if price is None:
                    continue
                # Compute 1-day change vs previous snapshot
                cur.execute(
                    """SELECT price_usd FROM cfd_price_snapshots
                       WHERE symbol = %s ORDER BY snapshot_date DESC LIMIT 1""",
                    (sym,),
                )
                prev = cur.fetchone()
                change_pct = None
                if prev and prev[0]:
                    change_pct = round((price - prev[0]) / prev[0] * 100, 2)

                cur.execute(
                    """INSERT INTO cfd_price_snapshots (symbol, snapshot_date, price_usd, change_pct)
                       VALUES (%s, %s, %s, %s)
                       ON CONFLICT (symbol, snapshot_date) DO UPDATE
                         SET price_usd = EXCLUDED.price_usd,
                             change_pct = EXCLUDED.change_pct""",
                    (sym, today, price, change_pct),
                )
                written += 1

        conn.commit()
        logger.info("Batch %d/%d — %d/%d priced",
                    i // BATCH_SIZE + 1,
                    (len(symbols) + BATCH_SIZE - 1) // BATCH_SIZE,
                    written, len(symbols))

        if i + BATCH_SIZE < len(symbols):
            await asyncio.sleep(BATCH_SLEEP)

    logger.info("Price snapshot done: %d symbols", written)
    return written


# ---------------------------------------------------------------------------
# News item extraction from today's research runs
# ---------------------------------------------------------------------------

# Global RSS sources injected into every symbol's raw_inputs — not symbol-specific,
# so they must not be stored in cfd_news_items (would make every symbol appear to
# have news coverage and inflate the cfd_news_items sentiment signal).
_GLOBAL_SOURCES = {"marketwatch", "macro_context"}


def extract_news_items(conn: psycopg.Connection) -> int:
    """Persist per-symbol news articles from raw_inputs into cfd_news_items.

    Skips global RSS sources (MarketWatch top-stories, macro calendar) that are
    injected into every symbol's prompt — only symbol-specific articles (Yahoo,
    Finnhub, Benzinga, SeekingAlpha, etc.) are stored so that the cfd_news_items
    table reflects genuine per-symbol coverage.
    """
    with conn.cursor() as cur:
        cur.execute(
            """SELECT id, symbol, raw_inputs->'news' as news_arr
               FROM cfd_research_runs
               WHERE run_date = CURRENT_DATE
                 AND raw_inputs->'news' IS NOT NULL
                 AND raw_inputs->'news' != 'null'::jsonb""",
        )
        runs = cur.fetchall()

    inserted = 0
    with conn.cursor() as cur:
        for run_id, symbol, news_arr in runs:
            if not news_arr:
                continue
            for article in (news_arr if isinstance(news_arr, list) else []):
                url       = article.get("url", "")
                headline  = article.get("headline", "")
                source    = article.get("source", "finnhub")
                pub_raw   = article.get("datetime_utc") or article.get("datetime")
                if not url:
                    continue
                if source.lower() in _GLOBAL_SOURCES:
                    continue
                try:
                    cur.execute(
                        """INSERT INTO cfd_news_items
                               (research_run_id, symbol, source, headline, url, published_at)
                           VALUES (%s, %s, %s, %s, %s, %s)
                           ON CONFLICT (research_run_id, url) DO NOTHING""",
                        (run_id, symbol, source.lower(), headline, url, pub_raw),
                    )
                    inserted += 1
                except Exception as exc:
                    logger.debug("news item skip %s: %s", url[:40], exc)

    conn.commit()
    logger.info("News items extracted: %d articles from %d runs", inserted, len(runs))
    return inserted


# ---------------------------------------------------------------------------
# Update price_at_decision on new runs
# ---------------------------------------------------------------------------

def backfill_price_at_decision(conn: psycopg.Connection) -> None:
    """Promote price from raw_inputs.fundamentals into price_at_decision column."""
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE cfd_research_runs
               SET price_at_decision = (raw_inputs->'fundamentals'->>'price')::FLOAT
               WHERE price_at_decision IS NULL
                 AND (raw_inputs->'fundamentals'->>'price') IS NOT NULL"""
        )
    conn.commit()
    logger.info("Backfilled price_at_decision")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run() -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        backfill_price_at_decision(conn)
        extract_news_items(conn)

    # Price snapshots use a fresh connection per batch (long-running)
    with psycopg.connect(DATABASE_URL) as conn:
        await snapshot_prices(conn)


if __name__ == "__main__":
    asyncio.run(run())

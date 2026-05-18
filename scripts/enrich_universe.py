"""enrich_universe.py — populate sector, industry, price_usd, market_cap for cfd_universe.

Fetches yfinance Ticker.info for every unenriched (or stale) symbol in the target
region. Run as a weekly k8s CronJob (Sunday 04:00 UTC) or on-demand.

Batches symbols to avoid hammering Yahoo Finance. Each batch of BATCH_SIZE symbols
is processed concurrently via asyncio.to_thread, then we sleep BATCH_SLEEP seconds
between batches.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from datetime import date, timedelta

import psycopg
import yfinance as yf
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "")
REGION = os.getenv("SYMBOL_REGION", "US")
STALE_DAYS = int(os.getenv("ENRICH_STALE_DAYS", "7"))
BATCH_SIZE = int(os.getenv("ENRICH_BATCH_SIZE", "20"))
BATCH_SLEEP = float(os.getenv("ENRICH_BATCH_SLEEP", "2.0"))
MAX_SYMBOLS = int(os.getenv("ENRICH_MAX_SYMBOLS", "0"))  # 0 = no limit


def fetch_info(symbol: str) -> dict:
    """Fetch yfinance info for one symbol. Returns empty dict on failure."""
    try:
        info = yf.Ticker(symbol).info
        return {
            "sector": info.get("sector") or info.get("sectorKey"),
            "industry": info.get("industry") or info.get("industryKey"),
            "price_usd": info.get("currentPrice") or info.get("regularMarketPrice"),
            "market_cap": info.get("marketCap"),
        }
    except Exception as exc:
        logger.debug("yfinance %s: %s", symbol, exc)
        return {}


async def enrich_batch(symbols: list[str]) -> dict[str, dict]:
    """Fetch info for a batch of symbols concurrently."""
    tasks = [asyncio.to_thread(fetch_info, s) for s in symbols]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    return {
        sym: res if isinstance(res, dict) else {}
        for sym, res in zip(symbols, results)
    }


def unenriched_symbols(conn: psycopg.Connection) -> list[str]:
    """Return symbols that are unenriched or stale."""
    cutoff = date.today() - timedelta(days=STALE_DAYS)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT symbol FROM cfd_universe
            WHERE region = %s
              AND active = TRUE
              AND (enriched_at IS NULL OR enriched_at::date < %s)
            ORDER BY symbol
            """,
            (REGION, cutoff),
        )
        return [r[0] for r in cur.fetchall()]


def write_batch(conn: psycopg.Connection, data: dict[str, dict]) -> int:
    """Upsert enriched data into cfd_universe. Returns count written."""
    written = 0
    with conn.cursor() as cur:
        for symbol, info in data.items():
            if not info:
                continue
            cur.execute(
                """
                UPDATE cfd_universe
                SET sector      = COALESCE(%s, sector),
                    industry    = COALESCE(%s, industry),
                    price_usd   = COALESCE(%s, price_usd),
                    market_cap  = COALESCE(%s, market_cap),
                    enriched_at = NOW()
                WHERE symbol = %s
                """,
                (
                    info.get("sector"),
                    info.get("industry"),
                    info.get("price_usd"),
                    info.get("market_cap"),
                    symbol,
                ),
            )
            written += 1
    conn.commit()
    return written


async def run(dry_run: bool = False) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        symbols = unenriched_symbols(conn)

    if MAX_SYMBOLS:
        symbols = symbols[:MAX_SYMBOLS]

    total = len(symbols)
    logger.info("Enriching %d %s symbols (batch=%d)", total, REGION, BATCH_SIZE)

    done = 0
    for i in range(0, total, BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        data = await enrich_batch(batch)
        filled = sum(1 for v in data.values() if v)
        logger.info(
            "Batch %d/%d: %d/%d symbols had data",
            i // BATCH_SIZE + 1,
            (total + BATCH_SIZE - 1) // BATCH_SIZE,
            filled,
            len(batch),
        )
        if not dry_run:
            with psycopg.connect(DATABASE_URL) as conn:
                written = write_batch(conn, data)
            done += written
        if i + BATCH_SIZE < total:
            await asyncio.sleep(BATCH_SLEEP)

    logger.info("Done. %d/%d symbols enriched.", done, total)


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--max", type=int, default=0, help="Limit symbols (0=all)")
    args = p.parse_args()
    if args.max:
        MAX_SYMBOLS = args.max
    asyncio.run(run(dry_run=args.dry_run))

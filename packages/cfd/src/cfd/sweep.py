"""Watchlist sweep orchestrator with asyncio rate limiting."""

from __future__ import annotations

import argparse
import json
import asyncio
import logging
import os
import time
from typing import Any

import psycopg
from dotenv import load_dotenv

from cfd.rate_limiter import RateLimiter
from cfd.telegram import format_sweep_summary, send_message

load_dotenv()

logger = logging.getLogger(__name__)


def fetch_watchlist(watchlist: str) -> list[str]:
    """Load symbols for *watchlist* from the ``cfd_watchlists`` table."""
    dsn = os.getenv("DATABASE_URL", "")
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT unnest(symbols) FROM cfd_watchlists WHERE name = %s",
                (watchlist,),
            )
            rows = cur.fetchall()
    return [r[0] for r in rows]


async def _run_one(
    symbol: str,
    strategy: str,
    finnhub_limiter: RateLimiter,
    yfinance_limiter: RateLimiter,
) -> dict[str, Any]:
    """Run research for a single symbol with rate limiting."""
    from cfd.research import run as research_run

    async with finnhub_limiter:
        async with yfinance_limiter:
            return await research_run(symbol, strategy=strategy)


def _extract_sector(result: dict[str, Any]) -> str:
    """Best-effort sector extraction from research result."""
    raw = result.get("raw_inputs", {})
    sector_data = raw.get("sector", {})
    if isinstance(sector_data, dict):
        return sector_data.get("sector_name", "")
    fundamentals = raw.get("fundamentals", {})
    if isinstance(fundamentals, dict):
        return fundamentals.get("sector", "")
    return ""


def _batch_write_results(results: list[dict[str, Any]], watchlist: str) -> None:
    """No-op: per-symbol DB writes are handled inside research.run() via write_report.

    research.run() calls insert_research_run with full dimension scores for each symbol.
    A redundant batch write here creates duplicate rows without dimension data.
    """
    logger.debug("Skipping redundant batch write - %d rows already written per-symbol", len(results))



async def run_sweep(
    watchlist: str,
    *,
    concurrency: int = 5,
    dry_run: bool = False,
    slice_start: int = 0,
    slice_end: int = 0,
    _fetch_watchlist=None,
    _batch_write=None,
    _send_message=None,
) -> dict[str, Any]:
    """Execute the sweep for all symbols in *watchlist*.

    Parameters
    ----------
    slice_start, slice_end:
        When ``slice_end > slice_start`` only ``symbols[slice_start:slice_end]``
        are processed.  Used for parallel Contabo dispatch.
    _fetch_watchlist, _batch_write, _send_message:
        Test injection points — when ``None`` the real implementations are used.
    """
    fetch_fn = _fetch_watchlist or fetch_watchlist
    write_fn = _batch_write or _batch_write_results
    send_fn = _send_message or send_message

    symbols = fetch_fn(watchlist)
    if slice_end > slice_start:
        symbols = symbols[slice_start:slice_end]

    if dry_run:
        for sym in symbols:
            print(sym)
        return {"symbols": symbols, "dry_run": True}

    finnhub_limiter = RateLimiter(max_calls=55, period=60)
    yfinance_limiter = RateLimiter(max_calls=1, period=1)
    sem = asyncio.Semaphore(concurrency)

    successes: list[dict[str, Any]] = []
    failures: list[str] = []
    start = time.monotonic()

    async def _guarded(symbol: str) -> None:
        async with sem:
            try:
                result = await _run_one(
                    symbol,
                    strategy=_watchlist_strategy(watchlist),
                    finnhub_limiter=finnhub_limiter,
                    yfinance_limiter=yfinance_limiter,
                )
                result["sector"] = _extract_sector(result)
                successes.append(result)
            except Exception as exc:
                logger.error("Research failed for %s: %s", symbol, exc)
                failures.append(symbol)

    await asyncio.gather(*[_guarded(s) for s in symbols])

    elapsed = time.monotonic() - start

    ranked = sorted(successes, key=lambda r: r["score"], reverse=True)

    # Batch write
    try:
        write_fn(ranked, watchlist)
    except Exception as exc:
        logger.error("Batch write failed: %s", exc)

    # Telegram: only log internally — Claude second-pass sends the only
    # user-facing message (after confirming signals). Raw Gemma4 results
    # are noisy and often contain unconfirmed BUYs that Claude rejects.
    summary = format_sweep_summary(
        ranked,
        watchlist=watchlist,
        total_symbols=len(symbols),
        failed_count=len(failures),
        runtime_seconds=elapsed,
    )
    logger.info("Sweep summary (not sent to Telegram — awaiting Claude confirmation):\n%s", summary)

    logger.info("Sweep complete: %d symbols ranked", len(ranked))

    return {
        "ranked": ranked,
        "failures": failures,
        "total": len(symbols),
        "runtime_seconds": elapsed,
    }


def _watchlist_strategy(watchlist: str) -> str:
    """Derive strategy from watchlist name."""
    if "large" in watchlist.lower():
        return "large-cap"
    return "small-cap"


def main() -> int:
    """CLI entry point for ``python -m cfd.sweep``."""
    parser = argparse.ArgumentParser(description="CFD watchlist sweep orchestrator")
    parser.add_argument("--watchlist", required=True, help="Watchlist name (e.g. small-cap-tech)")
    parser.add_argument("--dry-run", action="store_true", help="Print symbols without running")
    parser.add_argument("--concurrency", type=int, default=5, help="Max concurrent research tasks")
    parser.add_argument("--slice-start", type=int, default=0, help="Symbol slice start index (inclusive)")
    parser.add_argument("--slice-end",   type=int, default=0, help="Symbol slice end index (exclusive); 0 = no slice")
    args = parser.parse_args()

    import sys

    try:
        result = asyncio.run(
            run_sweep(
                args.watchlist,
                concurrency=args.concurrency,
                dry_run=args.dry_run,
                slice_start=args.slice_start,
                slice_end=args.slice_end,
            )
        )
        if not args.dry_run:
            logger.info(
                "Sweep finished: %d ranked, %d failed",
                len(result.get("ranked", [])),
                len(result.get("failures", [])),
            )
        return 0
    except Exception as exc:
        logger.error("Sweep failed: %s", exc)
        return 1


if __name__ == "__main__":
    import sys

    sys.exit(main())

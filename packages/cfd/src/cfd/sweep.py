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
    """Batch-insert successful results into ``cfd_research_runs``."""
    dsn = os.getenv("DATABASE_URL", "")
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            for r in results:
                cur.execute(
                    """INSERT INTO cfd_research_runs
                       (symbol, run_date, strategy, decision, score, confidence, raw_inputs)
                       VALUES (%s, CURRENT_DATE, %s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""",
                    (
                        r["symbol"],
                        r.get("strategy", watchlist),
                        r.get("decision", "PASS"),
                        r.get("score", 0.0),
                        r.get("confidence", "MEDIUM"),
                        json.dumps({k: v for k, v in r.items() if k not in ("symbol", "decision", "score", "confidence", "strategy")}),
                    ),
                )
        conn.commit()


async def run_sweep(
    watchlist: str,
    *,
    concurrency: int = 5,
    dry_run: bool = False,
    _fetch_watchlist=None,
    _batch_write=None,
    _send_message=None,
) -> dict[str, Any]:
    """Execute the sweep for all symbols in *watchlist*.

    Parameters
    ----------
    _fetch_watchlist, _batch_write, _send_message:
        Test injection points — when ``None`` the real implementations are used.
    """
    fetch_fn = _fetch_watchlist or fetch_watchlist
    write_fn = _batch_write or _batch_write_results
    send_fn = _send_message or send_message

    symbols = fetch_fn(watchlist)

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

    # Telegram summary
    summary = format_sweep_summary(
        ranked,
        watchlist=watchlist,
        total_symbols=len(symbols),
        failed_count=len(failures),
        runtime_seconds=elapsed,
    )
    try:
        await send_fn(summary)
    except Exception as exc:
        logger.error("Telegram send failed: %s", exc)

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
    args = parser.parse_args()

    import sys

    try:
        result = asyncio.run(
            run_sweep(args.watchlist, concurrency=args.concurrency, dry_run=args.dry_run)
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

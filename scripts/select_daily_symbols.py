"""select_daily_symbols.py — dynamically build today's research watchlist.

Runs at 05:45 UTC (before the 06:00 sweep CronJob). Pulls symbol mentions from:
  1. Reddit posts (last 48h) — $TICKER pattern from wallstreetbets/investing/etc.
  2. Finnhub general market news (last 24h) — $TICKER in headlines
  3. Recency fallback — symbols in cfd_universe not scored in > STALE_DAYS days

Updates cfd_watchlists WHERE name = TARGET_WATCHLIST with the selected symbols.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from collections import Counter as _Counter
from typing import Any

import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Config
# --------------------------------------------------------------------------- #
TARGET_WATCHLIST = os.getenv("TARGET_WATCHLIST", "daily")
STRATEGY = os.getenv("WATCHLIST_STRATEGY", "small-cap")
FINNHUB_KEY = os.getenv("FINNHUB_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
# Comma-separated: "US,UK,DE" or "ALL" to skip filter. Default includes EU majors.
_REGION_ENV = os.getenv("SYMBOL_REGION", "US,UK,DE,FR,AU,NL")
TARGET_REGIONS: list[str] | None = (
    None if _REGION_ENV.upper() == "ALL"
    else [r.strip() for r in _REGION_ENV.split(",") if r.strip()]
)

MIN_SYMBOLS = int(os.getenv("MIN_DAILY_SYMBOLS", "20"))
MAX_SYMBOLS = int(os.getenv("MAX_DAILY_SYMBOLS", "40"))
NEWS_LOOKBACK_HOURS = int(os.getenv("NEWS_LOOKBACK_HOURS", "48"))
STALE_DAYS = int(os.getenv("STALE_RESCORE_DAYS", "7"))

# Market-cap range for small/mid-cap strategy ($300M – $10B)
# Set SYMBOL_MIN_MARKET_CAP=0 and SYMBOL_MAX_MARKET_CAP=0 to disable the filter
SYMBOL_MIN_MARKET_CAP = int(os.getenv("SYMBOL_MIN_MARKET_CAP", "300_000_000"))   # $300M
SYMBOL_MAX_MARKET_CAP = int(os.getenv("SYMBOL_MAX_MARKET_CAP", "10_000_000_000")) # $10B

# No hardcoded mega-cap anchors — let discovery drive selection.
# Set ANCHOR_SYMBOLS env var to override (comma-separated) if needed.
ANCHOR_SYMBOLS: list[str] = [
    s.strip() for s in os.getenv("ANCHOR_SYMBOLS", "").split(",") if s.strip()
]

# Words that look like tickers but aren't (false positives in news text)
TICKER_BLOCKLIST: frozenset[str] = frozenset({
    "AM", "AN", "AT", "BE", "BY", "DO", "GO", "HE", "IF", "IN", "IS",
    "IT", "ME", "MY", "NO", "OF", "ON", "OR", "SO", "TO", "UP", "US",
    "WE", "PM", "AI", "EV", "CEO", "CFO", "IPO", "SEC", "ETF", "GDP",
    "CPI", "FED", "IMF", "WHO", "UN", "EU", "UK", "JP", "DE", "FR",
    "CA", "AU", "USD", "EUR", "GBP", "JPY", "BTC", "WSB", "DD",
    "ATH", "ATL", "YOY", "QOQ", "EPS", "PE", "PB", "ROE", "ROA",
    "LBO", "MBO", "SPY", "QQQ",  # keep SPY/QQQ in blocklist — they're ETFs
})


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def load_universe(conn: psycopg.Connection) -> set[str]:
    """Return active symbols filtered by region and market-cap range.

    When SYMBOL_MIN/MAX_MARKET_CAP are both > 0 the query filters strictly.
    Symbols with NULL market_cap are excluded so mega-caps without data
    don't slip through. Set both env vars to 0 to disable the filter.
    """
    if TARGET_REGIONS:
        placeholders = ",".join(["%s"] * len(TARGET_REGIONS))
        region_clause = f"AND region IN ({placeholders})"
        region_params: list[object] = TARGET_REGIONS
    else:
        region_clause = ""
        region_params = []

    if SYMBOL_MIN_MARKET_CAP > 0 and SYMBOL_MAX_MARKET_CAP > 0:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT symbol FROM cfd_universe
                   WHERE active = TRUE
                     {region_clause}
                     AND market_cap IS NOT NULL
                     AND market_cap BETWEEN %s AND %s""",
                (*region_params, SYMBOL_MIN_MARKET_CAP, SYMBOL_MAX_MARKET_CAP),
            )
            rows = cur.fetchall()
        logger.info(
            "Universe filtered to $%dM–$%dB market cap: %d symbols",
            SYMBOL_MIN_MARKET_CAP // 1_000_000,
            SYMBOL_MAX_MARKET_CAP // 1_000_000_000,
            len(rows),
        )
    else:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT symbol FROM cfd_universe WHERE active = TRUE {region_clause}",
                tuple(region_params),
            )
            rows = cur.fetchall()
    return {r[0] for r in rows}


def recently_scored(conn: psycopg.Connection, since: date) -> set[str]:
    """Return symbols that already have a research run on or after *since*."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT symbol FROM cfd_research_runs WHERE run_date >= %s",
            (since,),
        )
        rows = cur.fetchall()
    return {r[0] for r in rows}


def extract_tickers(text: str, universe: set[str]) -> list[str]:
    """Return valid universe tickers mentioned in *text*."""
    found = []
    # Dollar-sign pattern first (highest confidence)
    for m in re.findall(r"\$([A-Z]{1,5})", text):
        if m in universe and m not in TICKER_BLOCKLIST:
            found.append(m)
    # Plain uppercase word (2-5 chars) — lower confidence, weight less
    for m in re.findall(r"\b([A-Z]{2,5})\b", text):
        if m in universe and m not in TICKER_BLOCKLIST:
            found.append(m)
    return found


def mentions_from_reddit(conn: psycopg.Connection, universe: set[str]) -> Counter:
    """Extract $TICKER mentions from reddit posts in the last NEWS_LOOKBACK_HOURS."""
    counts: Counter = Counter()
    cutoff = f"NOW() - INTERVAL '{NEWS_LOOKBACK_HOURS} hours'"
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT title, body FROM reddit_posts WHERE fetched_at > {cutoff}"
        )
        rows = cur.fetchall()
    for title, body in rows:
        text = (title or "") + " " + (body or "")
        for ticker in extract_tickers(text, universe):
            counts[ticker] += 1
    logger.info("Reddit: %d posts → %d unique tickers", len(rows), len(counts))
    return counts


def mentions_from_finnhub(universe: set[str]) -> Counter:
    """Extract $TICKER mentions from Finnhub general market news (last 24h)."""
    counts: Counter = Counter()
    if not FINNHUB_KEY:
        logger.warning("FINNHUB_API_KEY not set — skipping Finnhub news")
        return counts
    try:
        url = f"https://finnhub.io/api/v1/news?category=general&token={FINNHUB_KEY}"
        with httpx.Client(timeout=10) as client:
            resp = client.get(url)
            resp.raise_for_status()
            articles = resp.json()
        for article in articles:
            text = (article.get("headline") or "") + " " + (article.get("summary") or "")
            # Only dollar-sign tickers from news — bare words too noisy
            for m in re.findall(r"\$([A-Z]{1,5})", text):
                if m in universe and m not in TICKER_BLOCKLIST:
                    counts[m] += 2  # weight dollar-sign mentions higher
        logger.info("Finnhub: %d articles → %d unique tickers", len(articles), len(counts))
    except Exception as exc:
        logger.warning("Finnhub news fetch failed: %s", exc)
    return counts


def stale_symbols(universe: set[str], scored_recently: set[str]) -> list[str]:
    """Return universe symbols not scored in the last STALE_DAYS, shuffled."""
    import random
    pool = sorted(universe - scored_recently)
    random.shuffle(pool)
    return pool


def update_watchlist(conn: psycopg.Connection, symbols: list[str]) -> None:
    """Upsert the daily watchlist with the selected symbols."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO cfd_watchlists (name, symbols, strategy)
            VALUES (%s, %s, %s)
            ON CONFLICT (name)
            DO UPDATE SET symbols = EXCLUDED.symbols
            """,
            (TARGET_WATCHLIST, symbols, STRATEGY),
        )
    conn.commit()
    logger.info("Updated watchlist '%s' with %d symbols", TARGET_WATCHLIST, len(symbols))


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #


def theme_candidates(conn: psycopg.Connection) -> list[str]:
    """Query cfd_universe for symbols matching today's top themes from cfd_themes table."""
    # Read top themes detected today by discover_candidates.py
    with conn.cursor() as cur:
        cur.execute(
            """SELECT theme, score FROM cfd_themes
               WHERE detected_at = CURRENT_DATE AND score > 0
               ORDER BY score DESC LIMIT 5"""
        )
        top_themes = [(r[0], r[1]) for r in cur.fetchall()]

    if not top_themes:
        logger.info("No themes detected today — skipping theme-driven candidates")
        return []

    # Label-based mapping (mirrors discover_candidates.THEME_LABELS)
    # Uses labels[] GIN index — much faster than ILIKE
    _THEME_LABELS: dict[str, list[str]] = {
        "nuclear_energy":     ["Utilities"],
        "solar_energy":       ["Utilities"],
        "renewable_energy":   ["Utilities"],
        "oil_gas":            ["Energy", "Oil", "Gas"],
        "ai_tech":            ["Technology", "Software"],
        "semiconductors":     ["Semiconductors", "Technology"],
        "quantum":            ["Technology"],
        "aerospace_defense":  ["Aerospace & Defense"],
        "space":              ["Aerospace & Defense"],
        "biotech_pharma":     ["Healthcare", "Biotechnology", "Drug", "Pharmaceuticals"],
        "ev_auto":            ["Consumer Cyclical", "Auto"],
        "macro_finance":      ["Financial Services", "Banks", "Insurance"],
        "trade_industrial":   ["Industrials", "Basic Materials"],
        "crypto":             ["Financial Services", "Capital Markets"],
        "fintech":            ["Financial Services", "Credit Services"],
        "consumer_tech":      ["Consumer Cyclical", "Communication Services"],
        "media_entertainment":["Communication Services", "Entertainment"],
        "metals_mining":      ["Basic Materials", "Gold", "Copper", "Steel", "Mining"],
        "cybersecurity":      ["Technology", "Software"],
    }

    MAX_PER_THEME = 5
    candidates: list[str] = []
    seen: set[str] = set()

    for theme, score in top_themes:
        sectors = _THEME_LABELS.get(theme, [])
        if not sectors:
            continue
        theme_labels = _THEME_LABELS.get(theme, sectors)
        if TARGET_REGIONS:
            theme_region_placeholders = ",".join(["%s"] * len(TARGET_REGIONS))
            theme_region_clause = f"AND region IN ({theme_region_placeholders})"
            theme_region_params: list[object] = list(TARGET_REGIONS)
        else:
            theme_region_clause = ""
            theme_region_params = []

        params: list[object] = [
            *theme_region_params,
            theme_labels,
            2.0,               # min price
            500.0,             # max price (CFD-friendly range)
            SYMBOL_MIN_MARKET_CAP,
            SYMBOL_MAX_MARKET_CAP,
            MAX_PER_THEME * 3,
        ]
        sql = f"""
            SELECT symbol FROM cfd_universe
            WHERE active = TRUE
              {theme_region_clause}
              AND labels && %s::text[]
              AND (price_usd IS NULL OR price_usd BETWEEN %s AND %s)
              AND market_cap BETWEEN %s AND %s
            ORDER BY market_cap ASC NULLS LAST LIMIT %s
        """
        with conn.cursor() as cur:
            cur.execute(sql, params)
            syms = [r[0] for r in cur.fetchall()]
        if syms:
            logger.info("Theme %-25s score=%-4d → %s", theme, score, syms[:MAX_PER_THEME])
        for sym in syms[:MAX_PER_THEME]:
            if sym not in seen:
                candidates.append(sym)
                seen.add(sym)

    logger.info("Theme-driven candidates (%d themes, %d symbols): %s", len(top_themes), len(candidates), candidates)
    return candidates


def _unlabeled_candidates(
    conn: psycopg.Connection,
    recently_scored_set: set[str],
    universe: set[str],
    limit: int = 5,
) -> list[str]:
    """Return symbols with empty labels array not scored recently — rotated coverage."""
    with conn.cursor() as cur:
        cur.execute(
            """SELECT symbol FROM cfd_universe
               WHERE active = TRUE
                 AND (labels = '{}' OR labels IS NULL)
                 AND market_cap BETWEEN %s AND %s
               ORDER BY enriched_at ASC NULLS FIRST
               LIMIT %s""",
            (SYMBOL_MIN_MARKET_CAP, SYMBOL_MAX_MARKET_CAP, limit * 3),
        )
        pool = [r[0] for r in cur.fetchall()]
    # Filter universe membership and not recently scored
    result = [s for s in pool if s in universe and s not in recently_scored_set]
    logger.info("Unlabeled fallback: %d candidates → %s", len(result[:limit]), result[:limit])
    return result[:limit]


def select_symbols(dry_run: bool = False) -> list[str]:
    with psycopg.connect(DATABASE_URL) as conn:
        universe = load_universe(conn)
        stale_cutoff = date.today() - timedelta(days=STALE_DAYS)
        scored = recently_scored(conn, stale_cutoff)

        # Theme-driven candidates (from discover_candidates.py)
        theme_syms = theme_candidates(conn)

        # Symbols with no labels still deserve coverage — pick up to 5 from the
        # unlabeled pool, rotated by least-recently-scored so we cycle through them.
        unlabeled_fill = _unlabeled_candidates(conn, scored, universe, limit=5)

        # Gather mention scores from all sources
        scores: Counter = Counter()

        reddit_counts = mentions_from_reddit(conn, universe)
        scores.update({k: v * 3 for k, v in reddit_counts.items()})  # reddit weight ×3

        finnhub_counts = mentions_from_finnhub(universe)
        scores.update({k: v * 2 for k, v in finnhub_counts.items()})  # finnhub weight ×2

        # Boost symbols scored recently with a BUY decision (momentum)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT symbol FROM cfd_research_runs
                WHERE decision = 'BUY'
                  AND run_date >= CURRENT_DATE - %s
                GROUP BY symbol
                """,
                (STALE_DAYS,),
            )
            recent_buys = {r[0] for r in cur.fetchall()}
        for sym in recent_buys:
            if sym in universe:
                scores[sym] += 4  # recent BUY boost

    # 1. News-driven selection (ranked by score)
    news_driven = [
        sym for sym, _ in scores.most_common()
        if sym in universe
    ]

    # 2. Anchor symbols (always include)
    anchors = [s for s in ANCHOR_SYMBOLS if s in universe]

    # 3. Stale fill-in (not scored recently, shuffled for rotation)
    stale_fill = [s for s in stale_symbols(universe, scored) if s not in set(news_driven + anchors)]

    # Combine: anchors + theme-driven + news-driven + unlabeled + stale fill-in
    selected: list[str] = []
    seen: set[str] = set()

    for sym in anchors + theme_syms + news_driven + unlabeled_fill + stale_fill:
        if sym not in seen:
            selected.append(sym)
            seen.add(sym)
        if len(selected) >= MAX_SYMBOLS:
            break

    # Ensure minimum
    if len(selected) < MIN_SYMBOLS:
        logger.warning(
            "Only %d symbols found — below MIN_SYMBOLS=%d; adding stale fill-in",
            len(selected), MIN_SYMBOLS,
        )
        for sym in stale_fill:
            if sym not in seen:
                selected.append(sym)
                seen.add(sym)
            if len(selected) >= MIN_SYMBOLS:
                break

    logger.info(
        "Selected %d symbols | themes: %d | from-news: %d | anchors: %d | unlabeled: %d | stale-fill: %d",
        len(selected),
        len([s for s in selected if s in set(theme_syms)]),
        len([s for s in selected if s in set(news_driven) and s not in set(theme_syms)]),
        len([s for s in selected if s in set(anchors)]),
        len([s for s in selected if s in set(unlabeled_fill)]),
        len([s for s in selected if s not in set(news_driven) and s not in set(anchors) and s not in set(theme_syms) and s not in set(unlabeled_fill)]),
    )

    if dry_run:
        logger.info("DRY RUN — not updating watchlist")
        for i, sym in enumerate(selected, 1):
            score = scores.get(sym, 0)
            source = "anchor" if sym in set(anchors) else ("news" if score > 0 else "stale")
            print(f"  {i:2}. {sym:<8} score={score:3} ({source})")
        return selected

    with psycopg.connect(DATABASE_URL) as conn:
        update_watchlist(conn, selected)

    return selected


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Select daily CFD research symbols from news")
    parser.add_argument("--dry-run", action="store_true", help="Print selection without updating DB")
    parser.add_argument("--min", type=int, help="Override MIN_DAILY_SYMBOLS")
    parser.add_argument("--max", type=int, help="Override MAX_DAILY_SYMBOLS")
    parser.add_argument(
        "--region",
        type=str,
        help="Override SYMBOL_REGION: comma-separated codes (e.g. US,UK,DE) or ALL to skip filter",
    )
    args = parser.parse_args()

    if args.min:
        MIN_SYMBOLS = args.min
    if args.max:
        MAX_SYMBOLS = args.max
    if args.region:
        _override = args.region
        TARGET_REGIONS = (  # type: ignore[assignment]
            None if _override.upper() == "ALL"
            else [r.strip() for r in _override.split(",") if r.strip()]
        )

    try:
        symbols = select_symbols(dry_run=args.dry_run)
        print(f"{'Would select' if args.dry_run else 'Selected'}: {symbols}")
        sys.exit(0)
    except Exception as exc:
        logger.error("Failed: %s", exc)
        import traceback; traceback.print_exc()
        sys.exit(1)

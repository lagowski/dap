"""discover_candidates.py — detect trending sector themes and find matching CFD candidates.

Pipeline (runs at 05:30 UTC before symbol selection):
  1. Scan reddit_posts + market_events + Finnhub news (last 48h) for keyword matches
  2. Score themes by mention frequency × source weight
  3. Map themes → yfinance sector/industry groups
  4. Query cfd_universe for symbols in those sectors (filtered by price/market_cap)
  5. Write detected themes to cfd_themes table
  6. Print candidate symbols (read by select_daily_symbols.py via DB)

The themes table drives symbol selection — select_daily_symbols.py reads today's
top themes and boosts matching symbols.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from collections import Counter, defaultdict
from datetime import date
from typing import Any

import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "")
FINNHUB_KEY = os.getenv("FINNHUB_API_KEY", "")
NEWS_LOOKBACK_HOURS = int(os.getenv("NEWS_LOOKBACK_HOURS", "48"))

# Price range for "discovery" candidates (cheap enough to be interesting)
MIN_PRICE = float(os.getenv("DISCOVERY_MIN_PRICE", "2.0"))
MAX_PRICE = float(os.getenv("DISCOVERY_MAX_PRICE", "500.0"))
MIN_MARKET_CAP = int(os.getenv("SYMBOL_MIN_MARKET_CAP", "300_000_000"))     # $300M
MAX_MARKET_CAP = int(os.getenv("SYMBOL_MAX_MARKET_CAP", "10_000_000_000"))  # $10B
MAX_CANDIDATES_PER_THEME = int(os.getenv("MAX_CANDIDATES_PER_THEME", "5"))

# ---------------------------------------------------------------------------
# Keyword → theme mapping (keyword in lowercase → theme label)
# ---------------------------------------------------------------------------
KEYWORD_THEMES: dict[str, str] = {
    # Nuclear / Energy
    "nuclear": "nuclear_energy",
    "uranium": "nuclear_energy",
    "reactor": "nuclear_energy",
    "fission": "nuclear_energy",
    "smr": "nuclear_energy",          # small modular reactor
    "enrichment": "nuclear_energy",
    "solar": "solar_energy",
    "wind energy": "renewable_energy",
    "clean energy": "renewable_energy",
    "renewable": "renewable_energy",
    "lng": "oil_gas",
    "natural gas": "oil_gas",
    "crude oil": "oil_gas",
    "opec": "oil_gas",
    # AI / Semiconductors
    "artificial intelligence": "ai_tech",
    "large language model": "ai_tech",
    "llm": "ai_tech",
    "data center": "ai_tech",
    "gpu": "semiconductors",
    "semiconductor": "semiconductors",
    "chip": "semiconductors",
    "foundry": "semiconductors",
    "quantum computing": "quantum",
    "quantum": "quantum",
    # Defense / Aerospace
    "defense": "aerospace_defense",
    "military": "aerospace_defense",
    "missile": "aerospace_defense",
    "drone": "aerospace_defense",
    "nato": "aerospace_defense",
    "pentagon": "aerospace_defense",
    "space launch": "space",
    "rocket": "space",
    "satellite": "space",
    "orbit": "space",
    # Healthcare / Biotech
    "fda approval": "biotech_pharma",
    "fda": "biotech_pharma",
    "drug trial": "biotech_pharma",
    "clinical trial": "biotech_pharma",
    "cancer": "biotech_pharma",
    "oncology": "biotech_pharma",
    "vaccine": "biotech_pharma",
    "alzheimer": "biotech_pharma",
    "ozempic": "biotech_pharma",
    "glp-1": "biotech_pharma",
    # EV / Auto
    "electric vehicle": "ev_auto",
    "ev battery": "ev_auto",
    "lithium": "ev_auto",
    "charging": "ev_auto",
    "autonomous": "ev_auto",
    "self-driving": "ev_auto",
    # Finance / Macro
    "interest rate": "macro_finance",
    "federal reserve": "macro_finance",
    "rate cut": "macro_finance",
    "rate hike": "macro_finance",
    "inflation": "macro_finance",
    "tariff": "trade_industrial",
    "trade war": "trade_industrial",
    "supply chain": "trade_industrial",
    # Crypto / Fintech
    "bitcoin": "crypto",
    "ethereum": "crypto",
    "crypto": "crypto",
    "blockchain": "crypto",
    "defi": "crypto",
    "fintech": "fintech",
    "payment": "fintech",
    # Consumer / Retail
    "ecommerce": "consumer_tech",
    "streaming": "media_entertainment",
    "gaming": "media_entertainment",
    "esports": "media_entertainment",
    # Metals / Mining
    "gold": "metals_mining",
    "silver": "metals_mining",
    "copper": "metals_mining",
    "rare earth": "metals_mining",
    "mining": "metals_mining",
    # Cybersecurity
    "cybersecurity": "cybersecurity",
    "ransomware": "cybersecurity",
    "hack": "cybersecurity",
    "breach": "cybersecurity",
}

# theme → yfinance sector/industry strings to match against cfd_universe
# Mapped to ACTUAL yfinance sector + industry strings (verified from cfd_universe)
THEME_SECTORS: dict[str, list[str]] = {
    "nuclear_energy":     ["Utilities"],
    "solar_energy":       ["Utilities"],
    "renewable_energy":   ["Utilities"],
    "oil_gas":            ["Energy", "Oil", "Gas"],
    "ai_tech":            ["Technology", "Software", "Information Technology Services"],
    "semiconductors":     ["Semiconductors", "Technology"],
    "quantum":            ["Technology"],
    "aerospace_defense":  ["Aerospace & Defense"],          # exact yfinance industry
    "space":              ["Aerospace & Defense"],
    "biotech_pharma":     ["Healthcare", "Biotechnology", "Drug Manufacturers", "Pharmaceuticals"],
    "ev_auto":            ["Consumer Cyclical", "Auto"],
    "macro_finance":      ["Financial Services", "Banks", "Insurance"],
    "trade_industrial":   ["Industrials", "Basic Materials"],
    "crypto":             ["Financial Services", "Capital Markets"],
    "fintech":            ["Financial Services", "Credit Services", "Capital Markets"],
    "consumer_tech":      ["Consumer Cyclical", "Communication Services"],
    "media_entertainment":["Communication Services", "Entertainment"],
    "metals_mining":      ["Basic Materials", "Gold", "Copper", "Steel", "Mining"],
    "cybersecurity":      ["Technology", "Software"],
}


# ---------------------------------------------------------------------------
# Text scanning
# ---------------------------------------------------------------------------

def scan_text(text: str) -> list[tuple[str, str]]:
    """Return list of (theme, matched_keyword) from text."""
    text_lower = text.lower()
    found = []
    for keyword, theme in KEYWORD_THEMES.items():
        if keyword in text_lower:
            found.append((theme, keyword))
    return found


def themes_from_reddit(conn: psycopg.Connection) -> Counter:
    counts: Counter = Counter()
    matched_keywords: dict[str, list[str]] = defaultdict(list)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT title, body FROM reddit_posts "
            f"WHERE fetched_at > NOW() - INTERVAL '{NEWS_LOOKBACK_HOURS} hours'"
        )
        rows = cur.fetchall()
    for title, body in rows:
        text = (title or "") + " " + (body or "")
        for theme, kw in scan_text(text):
            counts[theme] += 2
            if kw not in matched_keywords[theme]:
                matched_keywords[theme].append(kw)
    logger.info("Reddit: %d posts → %d themes", len(rows), len(counts))
    return counts, matched_keywords


def themes_from_market_events(conn: psycopg.Connection) -> Counter:
    counts: Counter = Counter()
    matched_keywords: dict[str, list[str]] = defaultdict(list)
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT title, summary, tags FROM market_events "
            f"WHERE created_at > NOW() - INTERVAL '{NEWS_LOOKBACK_HOURS} hours'"
        )
        rows = cur.fetchall()
    for title, summary, tags in rows:
        text = (title or "") + " " + (summary or "") + " " + " ".join(tags or [])
        for theme, kw in scan_text(text):
            counts[theme] += 3  # market_events = curated, weight higher
            if kw not in matched_keywords[theme]:
                matched_keywords[theme].append(kw)
    logger.info("market_events: %d rows → %d themes", len(rows), len(counts))
    return counts, matched_keywords


def themes_from_finnhub() -> tuple[Counter, dict]:
    counts: Counter = Counter()
    matched_keywords: dict[str, list[str]] = defaultdict(list)
    if not FINNHUB_KEY:
        return counts, matched_keywords
    try:
        url = f"https://finnhub.io/api/v1/news?category=general&token={FINNHUB_KEY}"
        with httpx.Client(timeout=10) as client:
            articles = client.get(url).json()
        for a in articles:
            text = (a.get("headline") or "") + " " + (a.get("summary") or "")
            for theme, kw in scan_text(text):
                counts[theme] += 2
                if kw not in matched_keywords[theme]:
                    matched_keywords[theme].append(kw)
        logger.info("Finnhub: %d articles → %d themes", len(articles), len(counts))
    except Exception as exc:
        logger.warning("Finnhub themes failed: %s", exc)
    return counts, matched_keywords


# ---------------------------------------------------------------------------
# Candidate discovery
# ---------------------------------------------------------------------------

# Theme → labels mapping (matches label_universe.py INDUSTRY_THEME rules)
THEME_LABELS: dict[str, list[str]] = {
    "nuclear_energy":    ["nuclear_energy", "utilities_electric"],
    "solar_energy":      ["solar_energy", "renewables"],
    "renewable_energy":  ["renewables", "solar_energy"],
    "oil_gas":           ["oil_gas", "energy"],
    "ai_tech":           ["ai_chips", "software", "cloud", "tech"],
    "semiconductors":    ["semiconductors", "ai_chips"],
    "quantum":           ["tech", "software"],
    "aerospace_defense": ["defense", "aerospace"],
    "space":             ["defense", "aerospace"],
    "biotech_pharma":    ["biotech", "pharma", "medtech"],
    "ev_auto":           ["auto_ev", "ev"],
    "macro_finance":     ["banking", "finance", "capital_markets"],
    "trade_industrial":  ["industrials", "manufacturing", "metals"],
    "crypto":            ["fintech", "capital_markets", "crypto"],
    "fintech":           ["fintech", "banking"],
    "consumer_tech":     ["ecommerce", "social_media", "consumer"],
    "media_entertainment":["entertainment", "gaming", "media"],
    "metals_mining":     ["gold_mining", "copper_mining", "steel", "metals"],
    "cybersecurity":     ["cybersecurity", "software"],
}


def find_candidates(conn: psycopg.Connection, theme: str) -> list[dict]:
    """Return cfd_universe symbols whose labels array contains a theme label.
    Uses GIN index on labels[] for fast lookup — no ILIKE needed.
    """
    theme_labels = THEME_LABELS.get(theme, THEME_SECTORS.get(theme, []))
    if not theme_labels:
        return []

    params: list[object] = [theme_labels]
    sql = """
        SELECT symbol, description, sector, industry, price_usd, market_cap
        FROM cfd_universe
        WHERE active = TRUE
          AND region = 'US'
          AND labels && %s::text[]
    """
    if MIN_PRICE > 0:
        sql += " AND (price_usd IS NULL OR price_usd >= %s)"
        params.append(MIN_PRICE)
    if MAX_PRICE > 0:
        sql += " AND (price_usd IS NULL OR price_usd <= %s)"
        params.append(MAX_PRICE)
    if MIN_MARKET_CAP > 0:
        sql += " AND market_cap >= %s"
        params.append(MIN_MARKET_CAP)
    if MAX_MARKET_CAP > 0:
        sql += " AND market_cap <= %s"
        params.append(MAX_MARKET_CAP)

    sql += " ORDER BY market_cap ASC NULLS LAST LIMIT %s"
    params.append(MAX_CANDIDATES_PER_THEME * 3)

    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]

    rows.sort(key=lambda r: (r.get("market_cap") or 999_999_999_999))
    return rows[:MAX_CANDIDATES_PER_THEME]


# ---------------------------------------------------------------------------
# DB persistence
# ---------------------------------------------------------------------------

def save_themes(
    conn: psycopg.Connection,
    scores: Counter,
    all_keywords: dict[str, list[str]],
    all_sources: dict[str, list[str]],
) -> None:
    today = date.today()
    with conn.cursor() as cur:
        for theme, score in scores.most_common():
            cur.execute(
                """
                INSERT INTO cfd_themes (detected_at, theme, score, keywords, sources)
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (detected_at, theme)
                DO UPDATE SET
                  score    = EXCLUDED.score,
                  keywords = EXCLUDED.keywords,
                  sources  = EXCLUDED.sources
                """,
                (
                    today,
                    theme,
                    score,
                    all_keywords.get(theme, []),
                    json.dumps(all_sources.get(theme, [])),
                ),
            )
    conn.commit()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def run(dry_run: bool = False) -> list[str]:
    with psycopg.connect(DATABASE_URL) as conn:
        # Gather theme scores from all sources
        total_scores: Counter = Counter()
        all_keywords: dict[str, list[str]] = defaultdict(list)
        all_sources: dict[str, list[str]] = defaultdict(list)

        for source_name, (scores, keywords) in [
            ("reddit",        themes_from_reddit(conn)),
            ("market_events", themes_from_market_events(conn)),
        ]:
            for theme, score in scores.items():
                total_scores[theme] += score
                for kw in keywords.get(theme, []):
                    if kw not in all_keywords[theme]:
                        all_keywords[theme].append(kw)
                all_sources[theme].append(source_name)

        fh_scores, fh_keywords = themes_from_finnhub()
        for theme, score in fh_scores.items():
            total_scores[theme] += score
            for kw in fh_keywords.get(theme, []):
                if kw not in all_keywords[theme]:
                    all_keywords[theme].append(kw)
            all_sources[theme].append("finnhub")

        # Top themes (score > 0)
        top_themes = [(t, s) for t, s in total_scores.most_common(10) if s > 0]
        logger.info("Top themes: %s", [(t, s) for t, s in top_themes[:5]])

        if not dry_run:
            save_themes(conn, total_scores, all_keywords, all_sources)

        # Discover candidates for top themes
        all_candidates: list[str] = []
        for theme, score in top_themes:
            candidates = find_candidates(conn, theme)
            syms = [c["symbol"] for c in candidates]
            if syms:
                logger.info(
                    "Theme %-25s score=%-4d → %s",
                    theme, score, syms
                )
            all_candidates.extend(syms)

        # Deduplicate preserving order
        seen: set[str] = set()
        unique: list[str] = []
        for s in all_candidates:
            if s not in seen:
                unique.append(s)
                seen.add(s)

        logger.info("Discovered %d theme-driven candidates", len(unique))
        return unique


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Detect themes and discover CFD candidates")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    candidates = run(dry_run=args.dry_run)
    print("Candidates:", candidates)

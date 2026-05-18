"""label_universe.py — assign 2-3 searchable labels to every symbol in cfd_universe.

Labels make news-driven discovery precise: WHERE 'defense' = ANY(labels)
instead of fragile ILIKE sector/industry matching.

Three label types per symbol (stored in labels TEXT[]):
  1. theme      — specific tradeable theme  (e.g. defense, ai_chips, biotech)
  2. sector_cls — broad sector class        (e.g. tech, healthcare, energy)
  3. cap_tier   — market cap bucket         (e.g. large_cap, mid_cap, small_cap)

Also enriches EU symbols (UK/DE/FR/NL/ES/SE/BE/DK/FI/PT/PL) via yfinance
using exchange suffixes (.L .DE .PA .AS .MC .ST .BR .CO .HE .LS .WA).

Run modes:
  python label_universe.py              # label all un-labelled symbols
  python label_universe.py --all        # re-label everything
  python label_universe.py --region US  # specific region only
  python label_universe.py --dry-run    # print without writing
"""
from __future__ import annotations

import asyncio
import logging
import os
import sys
from collections import Counter
from typing import Any

import psycopg
import yfinance as yf
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL  = os.getenv("DATABASE_URL", "")
BATCH_SIZE    = int(os.getenv("LABEL_BATCH_SIZE", "30"))
BATCH_SLEEP   = float(os.getenv("LABEL_BATCH_SLEEP", "1.5"))

# ---------------------------------------------------------------------------
# Exchange suffix map for EU enrichment via yfinance
# ---------------------------------------------------------------------------
REGION_SUFFIX: dict[str, list[str]] = {
    "UK": [".L"],
    "DE": [".DE", ".F"],
    "FR": [".PA"],
    "NL": [".AS"],
    "ES": [".MC"],
    "SE": [".ST"],
    "BE": [".BR"],
    "DK": [".CO"],
    "FI": [".HE"],
    "PT": [".LS"],
    "PL": [".WA"],
}

# ---------------------------------------------------------------------------
# ETF label rules  (ticker → labels)
# ---------------------------------------------------------------------------
ETF_LABELS: dict[str, list[str]] = {
    "SPY": ["us_equities", "index_etf", "large_cap"],
    "QQQ": ["tech", "index_etf", "large_cap"],
    "IVV": ["us_equities", "index_etf", "large_cap"],
    "DIA": ["us_equities", "index_etf", "large_cap"],
    "GLD": ["gold_mining", "commodities", "safe_haven"],
    "SLV": ["metals", "commodities", "safe_haven"],
    "GDX": ["gold_mining", "mining", "commodities"],
    "XLE": ["energy", "oil_gas", "large_cap"],
    "XLK": ["tech", "semiconductors", "large_cap"],
    "XLF": ["finance", "banking", "large_cap"],
    "XLV": ["healthcare", "pharma", "large_cap"],
    "XLI": ["industrials", "large_cap"],
    "XLB": ["materials", "mining", "large_cap"],
    "XLU": ["utilities", "utilities_electric", "large_cap"],
    "XLP": ["consumer_staples", "large_cap"],
    "XLY": ["consumer", "ecommerce", "large_cap"],
    "XHB": ["real_estate", "construction", "large_cap"],
    "ITB": ["real_estate", "construction", "large_cap"],
    "HYG": ["bonds", "credit", "finance"],
    "TBT": ["bonds", "macro", "finance"],
    "VNQ": ["reit", "real_estate", "large_cap"],
    "VGT": ["tech", "software", "large_cap"],
    "IBB": ["biotech", "pharma", "healthcare"],
    "OIH": ["oil_gas", "energy", "mid_cap"],
    "EEM": ["emerging_markets", "index_etf", "large_cap"],
    "EFA": ["international", "index_etf", "large_cap"],
    "EWG": ["eu_equities", "international", "large_cap"],
    "EWJ": ["asia_equities", "international", "large_cap"],
    "EWY": ["asia_equities", "international", "large_cap"],
    "EWZ": ["latam_equities", "international", "large_cap"],
    "EWW": ["latam_equities", "international", "large_cap"],
    "EWA": ["asia_equities", "international", "large_cap"],
    "FXI": ["china_equities", "international", "large_cap"],
    "ASHR": ["china_equities", "international", "large_cap"],
    "DBC": ["commodities", "energy", "materials"],
    "DBA": ["agriculture", "commodities", "materials"],
    "SSO": ["us_equities", "leveraged_etf", "large_cap"],
    "SVXY": ["volatility", "derivatives"],
    "VXXB": ["volatility", "derivatives"],
}

# ---------------------------------------------------------------------------
# Industry → theme labels  (first match wins; order matters)
# ---------------------------------------------------------------------------
INDUSTRY_THEME: list[tuple[str, list[str]]] = [
    # Semiconductors / AI hardware
    ("Semiconductor",             ["semiconductors", "ai_chips"]),
    ("Electronic Components",     ["semiconductors", "tech"]),
    # Software / Cloud
    ("Software - Infrastructure", ["cloud", "software"]),
    ("Software - Application",    ["software", "tech"]),
    ("Information Technology",    ["tech", "software"]),
    # Defense / Aerospace / Space
    ("Aerospace & Defense",       ["defense", "aerospace"]),
    # Auto / EV
    ("Auto Manufacturers",        ["auto_ev", "ev"]),
    ("Auto Parts",                ["auto_ev", "industrials"]),
    # Biotech / Pharma / MedTech
    ("Biotechnology",             ["biotech", "healthcare"]),
    ("Drug Manufacturers",        ["pharma", "healthcare"]),
    ("Diagnostics",               ["medtech", "healthcare"]),
    ("Medical Devices",           ["medtech", "healthcare"]),
    ("Medical Instruments",       ["medtech", "healthcare"]),
    # Energy
    ("Oil & Gas E&P",             ["oil_gas", "energy"]),
    ("Oil & Gas Integrated",      ["oil_gas", "energy"]),
    ("Oil & Gas Midstream",       ["oil_gas", "energy"]),
    ("Oil & Gas Refining",        ["oil_gas", "energy"]),
    ("Oil & Gas Equipment",       ["oil_gas", "energy"]),
    ("Oil & Gas",                 ["oil_gas", "energy"]),
    ("Coal",                      ["coal", "energy"]),
    ("Nuclear",                   ["nuclear_energy", "utilities"]),
    # Utilities
    ("Utilities - Regulated Electric", ["utilities_electric", "utilities"]),
    ("Utilities - Independent",        ["utilities_electric", "utilities"]),
    ("Utilities - Diversified",        ["utilities", "energy"]),
    ("Utilities",                      ["utilities"]),
    # Renewables
    ("Solar",                     ["solar_energy", "renewables"]),
    ("Renewable",                 ["renewables", "utilities"]),
    # Mining / Metals
    ("Uranium",                   ["nuclear_energy", "metals"]),
    ("Gold",                      ["gold_mining", "metals"]),
    ("Silver",                    ["metals", "commodities"]),
    ("Copper",                    ["copper_mining", "metals"]),
    ("Aluminum",                  ["metals", "materials"]),
    ("Steel",                     ["steel", "metals"]),
    ("Other Industrial Metals",   ["metals", "materials"]),
    ("Coking Coal",               ["metals", "materials"]),
    ("Agricultural Inputs",       ["agriculture", "materials"]),
    ("Lumber",                    ["materials", "construction"]),
    ("Specialty Chemicals",       ["chemicals", "materials"]),
    ("Chemicals",                 ["chemicals", "materials"]),
    ("Building Materials",        ["construction", "materials"]),
    # Finance
    ("Banks - Diversified",       ["banking", "finance"]),
    ("Banks - Regional",          ["banking", "finance"]),
    ("Banks",                     ["banking", "finance"]),
    ("Credit Services",           ["fintech", "finance"]),
    ("Financial Data",            ["fintech", "finance"]),
    ("Capital Markets",           ["capital_markets", "finance"]),
    ("Asset Management",          ["asset_management", "finance"]),
    ("Insurance",                 ["insurance", "finance"]),
    ("Financial Conglomerates",   ["finance", "diversified"]),
    ("Mortgage Finance",          ["real_estate", "finance"]),
    # Crypto adjacent
    ("Crypto",                    ["crypto", "fintech"]),
    # Internet / Media / Consumer
    ("Internet Retail",           ["ecommerce", "consumer"]),
    ("Internet Content",          ["social_media", "media"]),
    ("Electronic Gaming",         ["gaming", "entertainment"]),
    ("Electronic Arts",           ["gaming", "entertainment"]),
    ("Broadcasting",              ["media", "entertainment"]),
    ("Entertainment",             ["entertainment", "media"]),
    ("Advertising Agencies",      ["media", "marketing"]),
    ("Publishing",                ["media", "consumer"]),
    ("Leisure",                   ["consumer", "entertainment"]),
    # Telecom
    ("Telecom",                   ["telecom", "tech"]),
    ("Communication",             ["telecom", "media"]),
    # Real Estate / REITs
    ("REIT",                      ["reit", "real_estate"]),
    ("Real Estate Services",      ["real_estate"]),
    ("Real Estate",               ["real_estate"]),
    # Travel / Airlines
    ("Airlines",                  ["airlines", "travel"]),
    ("Hotels",                    ["travel", "consumer"]),
    ("Restaurants",               ["restaurants", "consumer"]),
    ("Gambling",                  ["gambling", "consumer"]),
    ("Travel Services",           ["travel", "consumer"]),
    # Industrial / Logistics
    ("Specialty Industrial",      ["industrials", "manufacturing"]),
    ("Engineering",               ["industrials", "construction"]),
    ("Integrated Freight",        ["logistics", "industrials"]),
    ("Trucking",                  ["logistics", "industrials"]),
    ("Farm & Heavy",              ["agriculture", "industrials"]),
    ("Packaging",                 ["packaging", "industrials"]),
    # Healthcare services
    ("Health Information",        ["healthcare_it", "healthcare"]),
    ("Healthcare Plans",          ["healthcare", "insurance"]),
    ("Medical Care",              ["healthcare", "consumer"]),
    # Consumer
    ("Apparel",                   ["apparel", "consumer"]),
    ("Luxury",                    ["luxury", "consumer"]),
    ("Footwear",                  ["apparel", "consumer"]),
    ("Specialty Retail",          ["retail", "consumer"]),
    ("Department Stores",         ["retail", "consumer"]),
    ("Home Improvement",          ["retail", "construction"]),
    ("Grocery",                   ["consumer_staples", "retail"]),
    ("Food",                      ["food", "consumer_staples"]),
    ("Beverages",                 ["beverages", "consumer_staples"]),
    ("Tobacco",                   ["tobacco", "consumer_staples"]),
    ("Household Products",        ["consumer_staples", "household"]),
    ("Personal Products",         ["consumer_staples", "household"]),
    # Defense electronics / Cybersecurity
    ("Security",                  ["cybersecurity", "tech"]),
    ("Electronic",                ["tech", "electronics"]),
]

# Fallback: sector → label when no industry match
SECTOR_FALLBACK: dict[str, str] = {
    "Technology":             "tech",
    "Healthcare":             "healthcare",
    "Energy":                 "energy",
    "Financial Services":     "finance",
    "Consumer Cyclical":      "consumer",
    "Consumer Defensive":     "consumer_staples",
    "Industrials":            "industrials",
    "Basic Materials":        "materials",
    "Utilities":              "utilities",
    "Real Estate":            "real_estate",
    "Communication Services": "media",
}

# Post-labelling fallback: symbols that still have labels='{}' after the main
# pass get a coarse label derived from their sector column so no symbol stays
# completely unlabelled.  Mirrors SECTOR_FALLBACK but uses the canonical names
# from cfd_universe.sector as populated by fetch_sector / yfinance.
SECTOR_FALLBACK_LABEL: dict[str, str] = {
    "Technology":             "tech",
    "Healthcare":             "healthcare",
    "Consumer Cyclical":      "consumer",
    "Consumer Defensive":     "consumer",
    "Financial Services":     "financials",
    "Industrials":            "industrials",
    "Basic Materials":        "metals",
    "Energy":                 "energy",
    "Real Estate":            "real_estate",
    "Communication Services": "tech",
    "Utilities":              "utilities",
}


# ---------------------------------------------------------------------------
# Label derivation
# ---------------------------------------------------------------------------

def cap_tier(market_cap: int | None) -> str | None:
    if not market_cap:
        return None
    if market_cap > 200_000_000_000:
        return "mega_cap"
    if market_cap > 10_000_000_000:
        return "large_cap"
    if market_cap > 2_000_000_000:
        return "mid_cap"
    if market_cap > 300_000_000:
        return "small_cap"
    return "micro_cap"


def derive_labels(
    sector: str | None,
    industry: str | None,
    market_cap: int | None,
    region: str = "US",
    is_etf: bool = False,
) -> list[str]:
    """Return 2-4 labels for a symbol."""
    labels: list[str] = []

    if is_etf:
        labels.append("etf")
        return labels  # ETF labels set separately from ETF_LABELS dict

    # Theme from industry (first match)
    for pattern, theme_labels in INDUSTRY_THEME:
        if industry and pattern.lower() in industry.lower():
            labels.extend(theme_labels[:2])
            break

    # Sector fallback if no industry match or extra slot
    if sector:
        sec_label = SECTOR_FALLBACK.get(sector)
        if sec_label and sec_label not in labels:
            labels.append(sec_label)

    # Cap tier
    tier = cap_tier(market_cap)
    if tier:
        labels.append(tier)

    # Region tag for non-US
    if region != "US":
        labels.append(f"{region.lower()}_equities")

    # Deduplicate preserving order, cap at 4
    seen: set[str] = set()
    result: list[str] = []
    for lbl in labels:
        if lbl not in seen:
            result.append(lbl)
            seen.add(lbl)
        if len(result) >= 4:
            break

    return result


# ---------------------------------------------------------------------------
# yfinance fetch with EU suffix fallback
# ---------------------------------------------------------------------------

def fetch_yf_info(symbol: str, region: str) -> dict[str, Any]:
    """Try symbol with region-appropriate exchange suffixes."""
    suffixes = [""] + REGION_SUFFIX.get(region, [])
    for sfx in suffixes:
        try:
            info = yf.Ticker(symbol + sfx).info
            if info.get("sector") or info.get("industry"):
                return {
                    "sector":     info.get("sector"),
                    "industry":   info.get("industry"),
                    "price_usd":  info.get("currentPrice") or info.get("regularMarketPrice"),
                    "market_cap": info.get("marketCap"),
                }
        except Exception:
            pass
    return {}


async def enrich_and_label_batch(
    rows: list[dict],
) -> list[dict]:
    """For each row: fetch yfinance if needed, then derive labels."""
    results = []

    async def _process(row: dict) -> dict:
        symbol  = row["symbol"]
        region  = row["region"]
        is_etf  = row["is_etf"]
        sector  = row["sector"]
        industry = row["industry"]
        market_cap = row["market_cap"]

        # ETF labels
        if is_etf:
            clean = symbol.replace("_CFD", "").replace(".ETF", "")
            labels = ETF_LABELS.get(clean, ["etf"])
        else:
            # Enrich EU symbols if not yet enriched
            if not sector and region in REGION_SUFFIX:
                info = await asyncio.to_thread(fetch_yf_info, symbol, region)
                if info:
                    sector     = info.get("sector")
                    industry   = info.get("industry")
                    market_cap = info.get("market_cap")
                    row.update({
                        "sector": sector, "industry": industry,
                        "price_usd": info.get("price_usd"), "market_cap": market_cap,
                        "enriched": True,
                    })

            labels = derive_labels(sector, industry, market_cap, region, is_etf)

        return {**row, "labels": labels}

    tasks = [_process(r) for r in rows]
    results = await asyncio.gather(*tasks)
    return results


# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

def load_symbols(
    conn: psycopg.Connection,
    region_filter: str | None,
    relabel_all: bool,
) -> list[dict]:
    where = "TRUE"
    if region_filter:
        where += f" AND region = '{region_filter}'"
    if not relabel_all:
        where += " AND (labels IS NULL OR labels = '{}')"

    with conn.cursor() as cur:
        cur.execute(
            f"""SELECT symbol, region, is_etf, sector, industry,
                       price_usd, market_cap
                FROM cfd_universe WHERE {where} ORDER BY symbol"""
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]


def write_batch(conn: psycopg.Connection, rows: list[dict]) -> int:
    written = 0
    with conn.cursor() as cur:
        for r in rows:
            labels = r.get("labels", [])
            if not labels:
                continue
            # Also update enrichment if we fetched EU data
            if r.get("enriched"):
                cur.execute(
                    """UPDATE cfd_universe
                       SET labels = %s, sector = COALESCE(%s, sector),
                           industry = COALESCE(%s, industry),
                           price_usd = COALESCE(%s, price_usd),
                           market_cap = COALESCE(%s, market_cap),
                           enriched_at = NOW()
                       WHERE symbol = %s""",
                    (labels, r.get("sector"), r.get("industry"),
                     r.get("price_usd"), r.get("market_cap"), r["symbol"]),
                )
            else:
                cur.execute(
                    "UPDATE cfd_universe SET labels = %s WHERE symbol = %s",
                    (labels, r["symbol"]),
                )
            written += 1
    conn.commit()
    return written


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

async def run(
    region_filter: str | None = None,
    relabel_all: bool = False,
    dry_run: bool = False,
) -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        symbols = load_symbols(conn, region_filter, relabel_all)

    total = len(symbols)
    logger.info(
        "Labelling %d symbols (region=%s, all=%s)",
        total, region_filter or "all", relabel_all
    )

    label_counts: Counter = Counter()
    done = 0

    for i in range(0, total, BATCH_SIZE):
        batch = symbols[i : i + BATCH_SIZE]
        labelled = await enrich_and_label_batch(batch)

        for row in labelled:
            for lbl in row.get("labels", []):
                label_counts[lbl] += 1

        if not dry_run:
            with psycopg.connect(DATABASE_URL) as conn:
                written = write_batch(conn, labelled)
            done += written

        if dry_run and i < 90:  # print first 3 batches
            for r in labelled:
                if r.get("labels"):
                    print(f"  {r['symbol']:<8} {r['region']:<4} → {r['labels']}")

        if i + BATCH_SIZE < total:
            await asyncio.sleep(BATCH_SLEEP)

    logger.info("Done. %d/%d symbols labelled.", done, total)
    logger.info(
        "Top labels: %s",
        label_counts.most_common(15),
    )

    # -----------------------------------------------------------------------
    # Post-pass: assign sector-derived fallback label to any symbol that still
    # has labels = '{}'.  Runs even in dry-run mode for visibility.
    # -----------------------------------------------------------------------
    if not dry_run:
        _apply_sector_fallback_labels(DATABASE_URL)


def _apply_sector_fallback_labels(database_url: str) -> None:
    """UPDATE cfd_universe: symbols still unlabelled get a coarse sector label.

    Any symbol whose sector is not in SECTOR_FALLBACK_LABEL gets 'other' so
    no symbol stays completely unlabelled after the labelling pipeline runs.
    """
    with psycopg.connect(database_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """SELECT symbol, sector FROM cfd_universe
                   WHERE (labels IS NULL OR labels = '{}')
                     AND sector IS NOT NULL"""
            )
            rows = cur.fetchall()

        if not rows:
            logger.info("Sector fallback: no unlabelled symbols with sector data found")
            return

        logger.info("Sector fallback: %d symbols still unlabelled — applying sector labels", len(rows))

        with conn.cursor() as cur:
            for symbol, sector in rows:
                fallback = SECTOR_FALLBACK_LABEL.get(sector, "other")
                cur.execute(
                    """UPDATE cfd_universe
                       SET labels = ARRAY[%s]
                       WHERE symbol = %s
                         AND (labels IS NULL OR labels = '{}')
                         AND sector IS NOT NULL""",
                    (fallback, symbol),
                )
        conn.commit()

    logger.info("Sector fallback: applied labels to %d symbols", len(rows))


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument("--region",    help="Only this region (US/UK/DE/FR...)")
    p.add_argument("--all",       action="store_true", help="Re-label even already-labelled symbols")
    p.add_argument("--dry-run",   action="store_true")
    p.add_argument("--batch-size",type=int, default=BATCH_SIZE)
    args = p.parse_args()

    BATCH_SIZE = args.batch_size
    asyncio.run(run(
        region_filter=args.region,
        relabel_all=args.all,
        dry_run=args.dry_run,
    ))

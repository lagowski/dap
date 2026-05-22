"""Fetch structured fundamentals JSON for a stock symbol.

Data source priority:
  1. yfinance with native symbol (works for US, some EU)
  2. yfinance with exchange suffix (EU/UK: .L .DE .PA .MC .ST .AS .WA .BR .CO .HE .LS)
  3. Finviz scrape (US only, when yfinance returns incomplete data)

Price field: if all sources return None, falls back to MT5 gateway.
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys

import requests
import yfinance

logger = logging.getLogger(__name__)
MT5_GATEWAY_URL = os.getenv("MT5_GATEWAY_URL", "http://10.0.0.1:8001")

# Maps yfinance .info keys -> output keys
FIELD_MAP: dict[str, str] = {
    "currentPrice":     "price",
    "marketCap":        "market_cap",
    "trailingPE":       "pe_ratio",
    "trailingEps":      "eps",
    "revenueGrowth":    "revenue_growth_yoy",
    "earningsGrowth":   "earnings_growth_yoy",
    "profitMargins":    "profit_margin",
    "debtToEquity":     "debt_equity",
    "currentRatio":     "current_ratio",
    "freeCashflow":     "free_cash_flow",
    "returnOnEquity":   "roe",
    "floatShares":      "float_shares",
    "sector":           "sector",
    "industry":         "industry",
}

_NUMERIC_FIELDS = {
    "price", "market_cap", "pe_ratio", "eps",
    "revenue_growth_yoy", "earnings_growth_yoy", "profit_margin",
    "debt_equity", "current_ratio", "free_cash_flow", "roe", "float_shares",
}

# Region → yfinance exchange suffix
_REGION_SUFFIX: dict[str, str] = {
    "UK": ".L",
    "DE": ".DE",
    "FR": ".PA",
    "ES": ".MC",
    "SE": ".ST",
    "NL": ".AS",
    "PL": ".WA",
    "BE": ".BR",
    "DK": ".CO",
    "FI": ".HE",
    "PT": ".LS",
}

# stockanalysis.com field names → our output keys (EU/UK fallback)
_SA_FIELD_MAP: dict[str, str] = {
    "P/E Ratio":       "pe_ratio",
    "EPS":             "eps",
    "Revenue Growth":  "revenue_growth_yoy",
    "Net Margin":      "profit_margin",
    "Market Cap":      "market_cap",
    "Debt / Equity":   "debt_equity",
    "Current Ratio":   "current_ratio",
    "FCF":             "free_cash_flow",
    "ROE":             "roe",
}

# Finviz field names → our output keys
_FINVIZ_FIELD_MAP: dict[str, str] = {
    "P/E":          "pe_ratio",
    "EPS (ttm)":    "eps",
    "Forward P/E":  "pe_forward",
    "PEG":          "peg_ratio",
    "Sector":       "sector",
    "Industry":     "industry",
}


def _safe_float(value: object) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_finviz_num(value: str) -> float | None:
    """Parse Finviz number strings like '4391.08B', '8.27', '-' → float or None."""
    if not value or value == "-":
        return None
    value = value.strip().replace(",", "")
    multipliers = {"B": 1e9, "M": 1e6, "K": 1e3, "T": 1e12}
    if value[-1].upper() in multipliers:
        try:
            return float(value[:-1]) * multipliers[value[-1].upper()]
        except ValueError:
            return None
    try:
        return float(value)
    except ValueError:
        return None


def _yfinance_info(ticker_symbol: str) -> dict:
    """Fetch yfinance info dict and map to output fields."""
    try:
        info = yfinance.Ticker(ticker_symbol).info
    except Exception:
        return {}
    result: dict = {}
    for yf_key, out_key in FIELD_MAP.items():
        raw = info.get(yf_key)
        if raw is None:
            continue
        result[out_key] = _safe_float(raw) if out_key in _NUMERIC_FIELDS else raw
    return result


def _finviz_fallback(symbol: str) -> dict:
    """Scrape Finviz for US symbol fundamentals. Returns partial dict on failure."""
    try:
        from finvizfinance.quote import finvizfinance as FinvizStock
        raw = FinvizStock(symbol).ticker_fundament()
        result: dict = {}
        for fv_key, out_key in _FINVIZ_FIELD_MAP.items():
            val = raw.get(fv_key)
            if val and val != "-":
                if out_key in _NUMERIC_FIELDS:
                    parsed = _parse_finviz_num(str(val))
                    if parsed is not None:
                        result[out_key] = parsed
                else:
                    result[out_key] = val
        # Market cap from Finviz if needed
        mc = _parse_finviz_num(raw.get("Market Cap", "-"))
        if mc:
            result["market_cap"] = mc
        if result:
            logger.debug("Finviz fallback provided: %s for %s", list(result.keys()), symbol)
        return result
    except Exception as exc:
        logger.debug("Finviz fallback failed for %s: %s", symbol, exc)
        return {}


def _mt5_price(symbol: str) -> float | None:
    """Get current price from MT5 gateway via mt5_name in cfd_universe."""
    try:
        import psycopg
        from dotenv import load_dotenv
        load_dotenv()
        db_url = os.getenv("DATABASE_URL", "")
        if not db_url:
            return None
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT mt5_name FROM cfd_universe WHERE symbol = %s AND active = true",
                    (symbol,)
                )
                row = cur.fetchone()
                if not row:
                    return None
                mt5_name = row[0]

        r = requests.get(
            f"{MT5_GATEWAY_URL}/api/market/symbols/{mt5_name}/tick",
            timeout=5,
        )
        if r.status_code == 200:
            tick = r.json()
            price = tick.get("last") or tick.get("bid")
            if price and price > 0:
                return float(price)

        r2 = requests.get(
            f"{MT5_GATEWAY_URL}/api/market/rates/{mt5_name}/from-pos",
            params={"timeframe": "D1", "start_pos": 0, "count": 1},
            timeout=5,
        )
        if r2.status_code == 200:
            rates = r2.json().get("rates", [])
            if rates:
                return float(rates[0]["close"])
    except Exception as exc:
        logger.debug("MT5 price fallback failed for %s: %s", symbol, exc)
    return None


def _get_region(symbol: str) -> str | None:
    """Look up the region for a symbol from cfd_universe."""
    try:
        import psycopg
        from dotenv import load_dotenv
        load_dotenv()
        db_url = os.getenv("DATABASE_URL", "")
        if not db_url:
            return None
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT region FROM cfd_universe WHERE symbol = %s AND active = true",
                    (symbol,)
                )
                row = cur.fetchone()
                return row[0] if row else None
    except Exception:
        return None


def _normalize_eu_ticker(symbol: str) -> str:
    """Normalize internal ticker to yfinance-compatible format for EU share classes.

    Scandinavian exchanges use share-class suffixes that yfinance requires as
    hyphenated uppercase:
      ERICb   → ERIC-B   (Swedish/Danish B-shares, append .ST/.CO)
      MAERSKa → MAERSK-A (Danish A-shares)
      LATO_B  → LATO-B   (underscore variant)
      VOLVb   → VOLV-B
    Regular tickers (BNZL, CSCO) are returned unchanged.
    """
    if symbol.endswith("_B"):
        return symbol[:-2] + "-B"
    if symbol.endswith("_A"):
        return symbol[:-2] + "-A"
    if len(symbol) > 2 and symbol[-1] == "b" and symbol[-2].isupper():
        return symbol[:-1] + "-B"
    if len(symbol) > 2 and symbol[-1] == "a" and symbol[-2].isupper():
        return symbol[:-1] + "-A"
    return symbol


def _stockanalysis_fallback(symbol: str, region: str | None) -> dict:
    """Scrape stockanalysis.com for EU/UK symbols still missing key fundamentals.

    Covers symbols where yfinance returns nothing (e.g. German small-caps,
    Nordic tickers not in yfinance coverage). Uses the /stocks/{ticker}/ page.
    """
    import httpx
    from bs4 import BeautifulSoup

    # stockanalysis uses lowercase tickers and strips share-class suffixes
    sa_ticker = symbol.lower().rstrip("ab").replace("_", "").replace("-", "")
    url = f"https://stockanalysis.com/stocks/{sa_ticker}/"
    try:
        resp = httpx.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; CFD-Research/1.0)"},
            timeout=8.0,
            follow_redirects=True,
        )
        if resp.status_code != 200:
            return {}
    except Exception as exc:
        logger.debug("stockanalysis.com request failed for %s: %s", symbol, exc)
        return {}

    soup = BeautifulSoup(resp.text, "lxml")
    result: dict = {}

    # Key stats are in <td> pairs — label then value
    for row in soup.select("table tr, div[class*='snapshot'] tr"):
        cells = row.find_all(["td", "th"])
        if len(cells) >= 2:
            label = cells[0].get_text(strip=True)
            value = cells[1].get_text(strip=True).replace(",", "").replace("%", "")
            out_key = _SA_FIELD_MAP.get(label)
            if out_key and out_key in _NUMERIC_FIELDS:
                parsed = _safe_float(value)
                if parsed is not None:
                    # Revenue growth and margins are percentages on SA
                    if out_key in ("revenue_growth_yoy", "profit_margin", "roe"):
                        parsed = parsed / 100.0
                    result[out_key] = parsed
            elif out_key:
                result[out_key] = value

    if result:
        logger.debug("stockanalysis.com provided %s for %s", list(result.keys()), symbol)
    return result


def _needs_fallback(result: dict) -> bool:
    """Return True if key fundamental fields are missing."""
    return result.get("eps") is None or result.get("pe_ratio") is None


def fetch_fundamentals(symbol: str) -> dict:
    """Return a dict of fundamental data for *symbol*.

    Tries yfinance first, then exchange-suffix yfinance for EU/UK stocks,
    then Finviz for US stocks when key fields are still missing.
    Price falls back to MT5 gateway if all sources return None.
    """
    result: dict = {"symbol": symbol}

    # 1. yfinance with native symbol
    yf_data = _yfinance_info(symbol)
    result.update(yf_data)

    # Look up region once — used for both EU suffix and US Finviz fallback
    region: str | None = None
    if _needs_fallback(result):
        region = _get_region(symbol)

    # 2. EU/UK: try with exchange suffix (+ share-class normalization) when key fields missing
    if _needs_fallback(result):
        suffix = _REGION_SUFFIX.get(region or "")
        if suffix:
            normalized = _normalize_eu_ticker(symbol)
            yf_suffix = _yfinance_info(normalized + suffix)
            for key, val in yf_suffix.items():
                if result.get(key) is None and val is not None:
                    result[key] = val
            if yf_suffix:
                logger.debug("Exchange suffix %s%s provided data for %s",
                             normalized, suffix, symbol)

    # 3. US: Finviz fallback when key fields still missing
    if _needs_fallback(result):
        if region == "US" or region is None:
            fv_data = _finviz_fallback(symbol)
            for key, val in fv_data.items():
                if result.get(key) is None and val is not None:
                    result[key] = val

    # 4. EU/UK: stockanalysis.com for symbols still empty after yfinance
    if _needs_fallback(result):
        if region and region not in ("US",):
            sa_data = _stockanalysis_fallback(symbol, region)
            for key, val in sa_data.items():
                if result.get(key) is None and val is not None:
                    result[key] = val

    # 4. Price: MT5 gateway as final fallback
    if result.get("price") is None:
        mt5_p = _mt5_price(symbol)
        if mt5_p is not None:
            result["price"] = mt5_p
            logger.debug("price for %s from MT5: %.4f", symbol, mt5_p)

    return result


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: fetch_fundamentals.py <SYMBOL>", file=sys.stderr)
        sys.exit(1)

    symbol = sys.argv[1]  # preserve case — share-class suffixes (ERICb, VOLVb) are case-sensitive
    data = fetch_fundamentals(symbol)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

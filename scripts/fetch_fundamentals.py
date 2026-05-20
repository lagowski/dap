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

    # 2. EU/UK: try with exchange suffix when key fields missing
    if _needs_fallback(result):
        suffix = _REGION_SUFFIX.get(region or "")
        if suffix:
            yf_suffix = _yfinance_info(symbol + suffix)
            for key, val in yf_suffix.items():
                if result.get(key) is None and val is not None:
                    result[key] = val
            if yf_suffix:
                logger.debug("Exchange suffix %s provided data for %s", suffix, symbol)

    # 3. US: Finviz fallback when key fields still missing
    if _needs_fallback(result):
        if region == "US" or region is None:
            fv_data = _finviz_fallback(symbol)
            for key, val in fv_data.items():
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

    symbol = sys.argv[1].upper()
    data = fetch_fundamentals(symbol)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

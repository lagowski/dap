"""Fetch structured fundamentals JSON for a stock symbol via yfinance.

Price field: if yfinance returns None (common for EU/UK symbols), falls back
to MT5 gateway using mt5_name from cfd_universe — MT5 has price for all CFDs.
All other fields (EPS, PE, revenue, etc.) are yfinance-only.
"""

from __future__ import annotations

import json
import logging
import os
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

# Numeric fields that need float() conversion to strip numpy types
_NUMERIC_FIELDS = {
    "price", "market_cap", "pe_ratio", "eps",
    "revenue_growth_yoy", "earnings_growth_yoy", "profit_margin",
    "debt_equity", "current_ratio", "free_cash_flow", "roe", "float_shares",
}


def _safe_float(value: object) -> float | None:
    """Convert *value* to a native Python float, or return None."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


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

        # Try tick first (live price), fall back to latest D1 bar close
        r = requests.get(
            f"{MT5_GATEWAY_URL}/api/market/symbols/{mt5_name}/tick",
            timeout=5,
        )
        if r.status_code == 200:
            tick = r.json()
            price = tick.get("last") or tick.get("bid")
            if price and price > 0:
                return float(price)

        # Fallback: latest D1 close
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


def fetch_fundamentals(symbol: str) -> dict:
    """Return a dict of fundamental data for *symbol*.

    Price comes from yfinance when available; falls back to MT5 gateway
    so EU/UK symbols that yfinance can't price still get a valid value.
    """
    ticker = yfinance.Ticker(symbol)
    info: dict = ticker.info

    result: dict[str, object] = {"symbol": symbol}

    for yf_key, out_key in FIELD_MAP.items():
        raw = info.get(yf_key)
        if out_key in _NUMERIC_FIELDS:
            result[out_key] = _safe_float(raw)
        else:
            result[out_key] = raw if raw is not None else None

    # Price fallback: yfinance often returns None for EU/UK CFDs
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

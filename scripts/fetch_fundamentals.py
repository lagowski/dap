"""Fetch structured fundamentals JSON for a stock symbol via yfinance."""

from __future__ import annotations

import json
import sys

import yfinance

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


def fetch_fundamentals(symbol: str) -> dict:
    """Return a dict of fundamental data for *symbol*."""
    ticker = yfinance.Ticker(symbol)
    info: dict = ticker.info

    result: dict[str, object] = {"symbol": symbol}

    for yf_key, out_key in FIELD_MAP.items():
        raw = info.get(yf_key)
        if out_key in _NUMERIC_FIELDS:
            result[out_key] = _safe_float(raw)
        else:
            result[out_key] = raw if raw is not None else None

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

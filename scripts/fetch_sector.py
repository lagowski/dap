"""Fetch sector ETF relative strength for a stock symbol via yfinance."""

from __future__ import annotations

import json
import sys
from typing import Any

import yfinance

# Maps yfinance sector names to their sector ETFs
SECTOR_ETF_MAP: dict[str, str] = {
    "Technology": "XLK",
    "Financial Services": "XLF",
    "Healthcare": "XLH",
    "Consumer Cyclical": "XLY",
    "Communication Services": "XLC",
    "Industrials": "XLI",
    "Consumer Defensive": "XLP",
    "Energy": "XLE",
    "Utilities": "XLU",
    "Real Estate": "XLRE",
    "Basic Materials": "XLB",
}


def fetch_sector(symbol: str) -> dict[str, Any]:
    """Return sector ETF data for *symbol*.

    Keys: symbol, sector_etf, etf_return_30d, relative_strength.
    """
    ticker = yfinance.Ticker(symbol)
    info = ticker.info
    sector = info.get("sector", "")

    sector_etf = SECTOR_ETF_MAP.get(sector, "SPY")

    # Get ETF 30-day return
    etf_ticker = yfinance.Ticker(sector_etf)
    etf_hist = etf_ticker.history(period="1mo")

    if etf_hist.empty:
        etf_return_30d = None
        relative_strength = None
    else:
        close = etf_hist["Close"]
        etf_return_30d = float((close.iloc[-1] / close.iloc[0]) - 1)

        # Get stock 30-day return for relative strength
        stock_hist = ticker.history(period="1mo")
        if stock_hist.empty:
            relative_strength = None
        else:
            stock_close = stock_hist["Close"]
            stock_return = float((stock_close.iloc[-1] / stock_close.iloc[0]) - 1)
            relative_strength = round(stock_return - etf_return_30d, 4) if etf_return_30d is not None else None

    return {
        "symbol": symbol,
        "sector_etf": sector_etf,
        "etf_return_30d": round(etf_return_30d, 4) if etf_return_30d is not None else None,
        "relative_strength": relative_strength,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: fetch_sector.py <SYMBOL>", file=sys.stderr)
        sys.exit(1)

    symbol = sys.argv[1].upper()
    data = fetch_sector(symbol)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

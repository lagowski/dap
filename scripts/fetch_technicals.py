"""Fetch technical indicators for a stock symbol via yfinance + pandas-ta."""

from __future__ import annotations

import json
import sys
from typing import Any

import pandas as pd
import yfinance
import pandas_ta as ta


def fetch_technicals(symbol: str) -> dict[str, Any]:
    """Return a dict of technical indicators for *symbol*.

    Keys: rsi_14, macd_signal, price_vs_50sma, price_vs_200sma.
    """
    ticker = yfinance.Ticker(symbol)
    hist: pd.DataFrame = ticker.history(period="1y")

    if hist.empty:
        raise ValueError(f"No price history found for {symbol}")

    close = hist["Close"]
    current_price = float(close.iloc[-1])

    # RSI 14
    rsi = ta.rsi(close, length=14)
    rsi_14 = float(rsi.iloc[-1]) if rsi is not None and not rsi.empty else None

    # MACD signal line
    macd_df = ta.macd(close)
    macd_signal = None
    if macd_df is not None and not macd_df.empty:
        signal_col = [c for c in macd_df.columns if "signal" in c.lower() or "MACDs" in c]
        if signal_col:
            macd_signal = float(macd_df[signal_col[0]].iloc[-1])

    # Price vs SMAs
    sma_50 = ta.sma(close, length=50)
    sma_200 = ta.sma(close, length=200)

    price_vs_50sma = None
    if sma_50 is not None and not sma_50.empty and pd.notna(sma_50.iloc[-1]):
        price_vs_50sma = round((current_price / float(sma_50.iloc[-1]) - 1) * 100, 2)

    price_vs_200sma = None
    if sma_200 is not None and not sma_200.empty and pd.notna(sma_200.iloc[-1]):
        price_vs_200sma = round((current_price / float(sma_200.iloc[-1]) - 1) * 100, 2)

    return {
        "symbol": symbol,
        "rsi_14": rsi_14,
        "macd_signal": macd_signal,
        "price_vs_50sma": price_vs_50sma,
        "price_vs_200sma": price_vs_200sma,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: fetch_technicals.py <SYMBOL>", file=sys.stderr)
        sys.exit(1)

    symbol = sys.argv[1].upper()
    data = fetch_technicals(symbol)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

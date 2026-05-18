"""Fetch technical indicators for a stock symbol via yfinance + pandas-ta."""

from __future__ import annotations

import json
import sys
from typing import Any

import pandas as pd
import yfinance
import pandas_ta as ta


def fetch_technicals(symbol: str) -> dict[str, Any]:
    """Return technical indicators + 60-day price history for *symbol*.

    Uses 6-month daily history (faster than 1y, sufficient for RSI/MACD/SMA-50).
    SMA-200 computed if data available, else None.
    price_history_60d: weekly closes for last 8 weeks — trend context for LLM.
    """
    ticker = yfinance.Ticker(symbol)
    hist: pd.DataFrame = ticker.history(period="6mo")

    if hist.empty:
        raise ValueError(f"No price history found for {symbol}")

    close = hist["Close"]
    current_price = float(close.iloc[-1])

    # RSI-14
    rsi = ta.rsi(close, length=14)
    rsi_14 = float(rsi.iloc[-1]) if rsi is not None and not rsi.empty else None

    # MACD signal
    macd_df = ta.macd(close)
    macd_signal = None
    if macd_df is not None and not macd_df.empty:
        signal_col = [c for c in macd_df.columns if "signal" in c.lower() or "MACDs" in c]
        if signal_col:
            macd_signal = float(macd_df[signal_col[0]].iloc[-1])

    # SMA-50 and SMA-200
    sma_50  = ta.sma(close, length=50)
    sma_200 = ta.sma(close, length=200)
    price_vs_50sma = price_vs_200sma = None
    if sma_50  is not None and not sma_50.empty  and pd.notna(sma_50.iloc[-1]):
        price_vs_50sma  = round((current_price / float(sma_50.iloc[-1])  - 1) * 100, 2)
    if sma_200 is not None and not sma_200.empty and pd.notna(sma_200.iloc[-1]):
        price_vs_200sma = round((current_price / float(sma_200.iloc[-1]) - 1) * 100, 2)

    # 60-day weekly price history — gives LLM trend/momentum context
    hist_60d = hist.tail(63)  # ~3 months covers 60 trading days
    weekly = hist_60d["Close"].resample("W").agg(["first", "last", "min", "max"])
    price_history = [
        {"week": str(idx.date()),
         "open": round(float(row["first"]), 2),
         "close": round(float(row["last"]), 2),
         "low":   round(float(row["min"]), 2),
         "high":  round(float(row["max"]), 2)}
        for idx, row in weekly.tail(9).iterrows()
    ]
    # Trend summary: % change first close → last close in window
    if len(price_history) >= 2:
        pct_60d = round((price_history[-1]["close"] - price_history[0]["open"]) / price_history[0]["open"] * 100, 2)
    else:
        pct_60d = None

    return {
        "symbol":          symbol,
        "rsi_14":          rsi_14,
        "macd_signal":     macd_signal,
        "price_vs_50sma":  price_vs_50sma,
        "price_vs_200sma": price_vs_200sma,
        "price_history_60d": price_history,
        "pct_change_60d":  pct_60d,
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

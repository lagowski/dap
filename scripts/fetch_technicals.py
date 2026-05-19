"""Fetch technical indicators — MT5 gateway primary, yfinance fallback.

Primary source: MT5 gateway at MT5_GATEWAY_URL (10.0.0.1:8001).
  - Uses mt5_name from cfd_universe (e.g. AAPL_CFD.US) for 100% CFD coverage
  - Covers EU/UK symbols that yfinance misses
  - GET /api/market/rates/{mt5_name}/from-pos?timeframe=D1&start_pos=0&count=90

Fallback: yfinance (US symbols with standard tickers).
"""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from typing import Any

import pandas as pd
import pandas_ta as ta
import requests

logger = logging.getLogger(__name__)

MT5_GATEWAY_URL = os.getenv("MT5_GATEWAY_URL", "http://10.0.0.1:8001")
MT5_TIMEOUT     = int(os.getenv("FETCH_TIMEOUT_SECONDS", "10"))


# ---------------------------------------------------------------------------
# MT5 path
# ---------------------------------------------------------------------------

def _get_mt5_name(symbol: str) -> str | None:
    """Look up mt5_name for symbol from cfd_universe."""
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
                return row[0] if row else None
    except Exception as exc:
        logger.debug("mt5_name lookup failed for %s: %s", symbol, exc)
        return None


def _fetch_mt5_rates(mt5_name: str, count: int = 90) -> list[dict]:
    """Fetch daily OHLC bars from MT5 gateway. Returns [] on failure."""
    try:
        # Activate symbol in MT5 watchlist (no-op if already active)
        requests.post(
            f"{MT5_GATEWAY_URL}/api/market/symbols/{mt5_name}/select",
            params={"select": "true"},
            timeout=5,
        )
        r = requests.get(
            f"{MT5_GATEWAY_URL}/api/market/rates/{mt5_name}/from-pos",
            params={"timeframe": "D1", "start_pos": 0, "count": count},
            timeout=MT5_TIMEOUT,
        )
        r.raise_for_status()
        return r.json().get("rates", [])
    except Exception as exc:
        logger.debug("MT5 rates fetch failed for %s: %s", mt5_name, exc)
        return []


def _technicals_from_rates(symbol: str, rates: list[dict]) -> dict[str, Any]:
    """Compute indicators from MT5 OHLC bars (newest-first from gateway)."""
    # MT5 from-pos returns newest first — reverse for chronological order
    rates_asc = list(reversed(rates))

    closes = pd.Series([r["close"] for r in rates_asc])
    current_price = float(closes.iloc[-1])

    # RSI-14
    rsi = ta.rsi(closes, length=14)
    rsi_14 = float(rsi.iloc[-1]) if rsi is not None and not rsi.empty and pd.notna(rsi.iloc[-1]) else None

    # MACD signal
    macd_signal = None
    macd_df = ta.macd(closes)
    if macd_df is not None and not macd_df.empty:
        sig_cols = [c for c in macd_df.columns if "signal" in c.lower() or "MACDs" in c]
        if sig_cols and pd.notna(macd_df[sig_cols[0]].iloc[-1]):
            macd_signal = float(macd_df[sig_cols[0]].iloc[-1])

    # SMA-50 / SMA-200
    sma_50 = ta.sma(closes, length=50)
    sma_200 = ta.sma(closes, length=200)
    price_vs_50sma = price_vs_200sma = None
    if sma_50 is not None and not sma_50.empty and pd.notna(sma_50.iloc[-1]):
        price_vs_50sma = round((current_price / float(sma_50.iloc[-1]) - 1) * 100, 2)
    if sma_200 is not None and not sma_200.empty and pd.notna(sma_200.iloc[-1]):
        price_vs_200sma = round((current_price / float(sma_200.iloc[-1]) - 1) * 100, 2)

    # Weekly price history (last 9 weeks) for LLM trend context
    last_63 = rates_asc[-63:]
    price_history: list[dict] = []
    if last_63:
        df = pd.DataFrame(last_63)
        df["date"] = pd.to_datetime(df["time"], unit="s", utc=True)
        df = df.set_index("date")
        weekly = df["close"].resample("W").agg(["first", "last", "min", "max"])
        for idx, row in weekly.tail(9).iterrows():
            if pd.notna(row["first"]):
                price_history.append({
                    "week":  str(idx.date()),
                    "open":  round(float(row["first"]), 2),
                    "close": round(float(row["last"]),  2),
                    "low":   round(float(row["min"]),   2),
                    "high":  round(float(row["max"]),   2),
                })

    pct_60d = None
    if len(price_history) >= 2 and price_history[0]["open"]:
        pct_60d = round(
            (price_history[-1]["close"] - price_history[0]["open"])
            / price_history[0]["open"] * 100, 2
        )

    return {
        "symbol":            symbol,
        "rsi_14":            rsi_14,
        "macd_signal":       macd_signal,
        "price_vs_50sma":    price_vs_50sma,
        "price_vs_200sma":   price_vs_200sma,
        "price_history_60d": price_history,
        "pct_change_60d":    pct_60d,
        "source":            "mt5",
    }


# ---------------------------------------------------------------------------
# yfinance fallback (unchanged logic)
# ---------------------------------------------------------------------------

def _fetch_yfinance(symbol: str) -> dict[str, Any]:
    import yfinance
    ticker = yfinance.Ticker(symbol)
    hist = ticker.history(period="6mo")
    if hist.empty:
        raise ValueError(f"No price history found for {symbol}")

    close = hist["Close"]
    current_price = float(close.iloc[-1])

    rsi = ta.rsi(close, length=14)
    rsi_14 = float(rsi.iloc[-1]) if rsi is not None and not rsi.empty else None

    macd_df = ta.macd(close)
    macd_signal = None
    if macd_df is not None and not macd_df.empty:
        sig_cols = [c for c in macd_df.columns if "signal" in c.lower() or "MACDs" in c]
        if sig_cols:
            macd_signal = float(macd_df[sig_cols[0]].iloc[-1])

    sma_50  = ta.sma(close, length=50)
    sma_200 = ta.sma(close, length=200)
    price_vs_50sma = price_vs_200sma = None
    if sma_50  is not None and not sma_50.empty  and pd.notna(sma_50.iloc[-1]):
        price_vs_50sma  = round((current_price / float(sma_50.iloc[-1])  - 1) * 100, 2)
    if sma_200 is not None and not sma_200.empty and pd.notna(sma_200.iloc[-1]):
        price_vs_200sma = round((current_price / float(sma_200.iloc[-1]) - 1) * 100, 2)

    hist_60d = hist.tail(63)
    weekly = hist_60d["Close"].resample("W").agg(["first", "last", "min", "max"])
    price_history = [
        {"week": str(idx.date()), "open": round(float(r["first"]), 2),
         "close": round(float(r["last"]), 2), "low": round(float(r["min"]), 2),
         "high": round(float(r["max"]), 2)}
        for idx, r in weekly.tail(9).iterrows()
    ]
    pct_60d = None
    if len(price_history) >= 2:
        pct_60d = round(
            (price_history[-1]["close"] - price_history[0]["open"])
            / price_history[0]["open"] * 100, 2
        )

    return {
        "symbol": symbol, "rsi_14": rsi_14, "macd_signal": macd_signal,
        "price_vs_50sma": price_vs_50sma, "price_vs_200sma": price_vs_200sma,
        "price_history_60d": price_history, "pct_change_60d": pct_60d,
        "source": "yfinance",
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def fetch_technicals(symbol: str, mt5_name: str | None = None) -> dict[str, Any]:
    """Return technical indicators + price history. MT5 primary, yfinance fallback."""
    # Try MT5 first
    name = mt5_name or _get_mt5_name(symbol)
    if name:
        rates = _fetch_mt5_rates(name)
        if len(rates) >= 15:  # need enough bars for RSI-14
            logger.debug("fetch_technicals %s via MT5 (%s, %d bars)", symbol, name, len(rates))
            return _technicals_from_rates(symbol, rates)
        logger.debug("MT5 returned only %d bars for %s — falling back to yfinance", len(rates), symbol)

    # yfinance fallback
    logger.debug("fetch_technicals %s via yfinance", symbol)
    return _fetch_yfinance(symbol)


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: fetch_technicals.py <SYMBOL>", file=sys.stderr)
        sys.exit(1)
    symbol = sys.argv[1].upper()
    data = fetch_technicals(symbol)
    print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()

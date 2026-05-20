"""Fill outcomes — track price moves after every scored symbol.

Runs Monday 07:30 UTC. For each symbol scored 1/5/10/30/60/90 days ago,
fetches the closing price on that offset date and computes return.

Tracks ALL decisions (BUY, PASS, HOLD, REDUCE) — not just BUYs — so we
can correlate feature combinations with actual price jumps regardless of
what the model decided.
"""

from __future__ import annotations

import logging
import os
from datetime import date, timedelta
from typing import Any

import requests
import yfinance as yf
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

# Day offsets to fill — short-term (1/5/10d) + medium-term (30/60/90d)
OFFSETS = [1, 5, 10, 30, 60, 90]

MT5_GATEWAY_URL = os.getenv("MT5_GATEWAY_URL", "http://10.0.0.1:8001")

QUERY_SQL = """\
SELECT r.id, r.symbol, r.run_date, r.price_at_decision,
       u.mt5_name
  FROM cfd_research_runs r
  LEFT JOIN cfd_universe u ON u.symbol = r.symbol
 WHERE r.run_date = ANY(%s)
"""

UPSERT_SQL = """\
INSERT INTO cfd_outcomes (
    research_run_id, price_at_call,
    price_1d,  price_5d,  price_10d,
    price_30d, price_60d, price_90d,
    return_1d,  return_5d,  return_10d,
    return_30d, return_60d, return_90d,
    filled_at
) VALUES (
    %(research_run_id)s, %(price_at_call)s,
    %(price_1d)s,  %(price_5d)s,  %(price_10d)s,
    %(price_30d)s, %(price_60d)s, %(price_90d)s,
    %(return_1d)s,  %(return_5d)s,  %(return_10d)s,
    %(return_30d)s, %(return_60d)s, %(return_90d)s,
    now()
)
ON CONFLICT (research_run_id) DO UPDATE SET
    price_at_call = COALESCE(EXCLUDED.price_at_call, cfd_outcomes.price_at_call),
    price_1d   = COALESCE(EXCLUDED.price_1d,  cfd_outcomes.price_1d),
    price_5d   = COALESCE(EXCLUDED.price_5d,  cfd_outcomes.price_5d),
    price_10d  = COALESCE(EXCLUDED.price_10d, cfd_outcomes.price_10d),
    price_30d  = COALESCE(EXCLUDED.price_30d, cfd_outcomes.price_30d),
    price_60d  = COALESCE(EXCLUDED.price_60d, cfd_outcomes.price_60d),
    price_90d  = COALESCE(EXCLUDED.price_90d, cfd_outcomes.price_90d),
    return_1d  = COALESCE(EXCLUDED.return_1d,  cfd_outcomes.return_1d),
    return_5d  = COALESCE(EXCLUDED.return_5d,  cfd_outcomes.return_5d),
    return_10d = COALESCE(EXCLUDED.return_10d, cfd_outcomes.return_10d),
    return_30d = COALESCE(EXCLUDED.return_30d, cfd_outcomes.return_30d),
    return_60d = COALESCE(EXCLUDED.return_60d, cfd_outcomes.return_60d),
    return_90d = COALESCE(EXCLUDED.return_90d, cfd_outcomes.return_90d),
    filled_at  = now()
"""


def _get_connection() -> Any:
    import psycopg
    return psycopg.connect(os.environ["DATABASE_URL"])


def _mt5_close(mt5_name: str, target_date: date) -> float | None:
    """Fetch closing price from MT5 gateway for a given date."""
    if not mt5_name:
        return None
    try:
        # Get D1 bar containing target_date
        r = requests.get(
            f"{MT5_GATEWAY_URL}/api/market/rates/{mt5_name}/from",
            params={
                "timeframe": "D1",
                "from_date": target_date.isoformat(),
                "count": 3,
            },
            timeout=5,
        )
        if r.status_code == 200:
            rates = r.json().get("rates", [])
            for bar in rates:
                bar_date = date.fromisoformat(bar.get("time", "")[:10]) if bar.get("time") else None
                if bar_date and bar_date >= target_date:
                    return float(bar["close"])
    except Exception as exc:
        logger.debug("MT5 close failed for %s @ %s: %s", mt5_name, target_date, exc)
    return None


def _yf_close(symbol: str, target_date: date) -> float | None:
    """Fetch closing price from yfinance for a given date (±3 trading days)."""
    try:
        df = yf.download(
            symbol,
            start=target_date,
            end=target_date + timedelta(days=4),
            progress=False,
            auto_adjust=True,
        )
        if not df.empty:
            return float(df["Close"].iloc[0])
    except Exception as exc:
        logger.debug("yfinance close failed for %s @ %s: %s", symbol, target_date, exc)
    return None


def _close_price(symbol: str, mt5_name: str | None, target_date: date) -> float | None:
    """MT5 primary → yfinance fallback."""
    price = _mt5_close(mt5_name or "", target_date)
    if price is None:
        price = _yf_close(symbol, target_date)
    return price


def _return(price_at_call: float | None, price_nd: float | None) -> float | None:
    if price_at_call is None or price_nd is None or price_at_call == 0:
        return None
    return (price_nd - price_at_call) / price_at_call


def fill_outcomes(conn: Any) -> int:
    today = date.today()
    target_dates = [today - timedelta(days=d) for d in OFFSETS]

    cur = conn.cursor()
    cur.execute(QUERY_SQL, (target_dates,))
    rows = cur.fetchall()
    logger.info("Found %d runs to process (all decisions, offsets %s)", len(rows), OFFSETS)

    count = 0
    for run_id, symbol, run_date, stored_price, mt5_name in rows:
        days_elapsed = (today - run_date).days

        # price_at_call: use stored price_at_decision if available, else fetch retroactively
        price_at_call = stored_price or _close_price(symbol, mt5_name, run_date)

        params: dict[str, Any] = {"research_run_id": run_id, "price_at_call": price_at_call}
        for d in OFFSETS:
            params[f"price_{d}d"] = None
            params[f"return_{d}d"] = None

        for offset in OFFSETS:
            if days_elapsed >= offset:
                outcome_date = run_date + timedelta(days=offset)
                p = _close_price(symbol, mt5_name, outcome_date)
                params[f"price_{offset}d"] = p
                params[f"return_{offset}d"] = _return(price_at_call, p)

        cur.execute(UPSERT_SQL, params)
        count += 1

    conn.commit()
    logger.info("Filled %d outcomes", count)
    return count


if __name__ == "__main__":
    conn = _get_connection()
    try:
        fill_outcomes(conn)
    finally:
        conn.close()

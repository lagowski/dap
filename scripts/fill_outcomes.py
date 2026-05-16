"""Fill outcomes — fetch 30/60/90d prices for past BUY calls."""

from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

import yfinance as yf


OFFSETS = [30, 60, 90]

QUERY_SQL = """\
SELECT id, symbol, run_date
  FROM cfd_research_runs
 WHERE decision = 'BUY'
   AND run_date IN (%s, %s, %s)
"""

UPSERT_SQL = """\
INSERT INTO cfd_outcomes (research_run_id, price_at_call,
       price_30d, price_60d, price_90d,
       return_30d, return_60d, return_90d, filled_at)
VALUES (%(research_run_id)s, %(price_at_call)s,
        %(price_30d)s, %(price_60d)s, %(price_90d)s,
        %(return_30d)s, %(return_60d)s, %(return_90d)s, now())
ON CONFLICT (research_run_id) DO UPDATE SET
  price_at_call = COALESCE(EXCLUDED.price_at_call, cfd_outcomes.price_at_call),
  price_30d     = COALESCE(EXCLUDED.price_30d, cfd_outcomes.price_30d),
  price_60d     = COALESCE(EXCLUDED.price_60d, cfd_outcomes.price_60d),
  price_90d     = COALESCE(EXCLUDED.price_90d, cfd_outcomes.price_90d),
  return_30d    = COALESCE(EXCLUDED.return_30d, cfd_outcomes.return_30d),
  return_60d    = COALESCE(EXCLUDED.return_60d, cfd_outcomes.return_60d),
  return_90d    = COALESCE(EXCLUDED.return_90d, cfd_outcomes.return_90d),
  filled_at     = now()
"""


def _get_connection() -> Any:
    """Create a psycopg connection from AI_MODEL_DB_* env vars."""
    from dotenv import load_dotenv
    import psycopg

    load_dotenv()
    return psycopg.connect(
        host=os.environ["AI_MODEL_DB_HOST"],
        port=int(os.environ["AI_MODEL_DB_PORT"]),
        dbname=os.environ["AI_MODEL_DB_NAME"],
        user=os.environ["AI_MODEL_DB_USER"],
        password=os.environ["AI_MODEL_DB_PASSWORD"],
    )


def _fetch_close_price(symbol: str, target_date: date) -> float | None:
    """Fetch the closing price for a symbol on a given date. Returns None if unavailable."""
    df = yf.download(symbol, start=target_date, end=target_date + timedelta(days=1), progress=False)
    if df.empty:
        return None
    return float(df["Close"].iloc[0])


def _compute_return(price_at_call: float | None, price_nd: float | None) -> float | None:
    """Compute percentage return; returns None if either price is missing."""
    if price_at_call is None or price_nd is None or price_at_call == 0:
        return None
    return (price_nd - price_at_call) / price_at_call


def fill_outcomes(conn: Any) -> int:
    """Find BUY calls from 30/60/90 days ago, fetch prices, upsert outcomes."""
    today = date.today()
    target_dates = [today - timedelta(days=d) for d in OFFSETS]

    cur = conn.cursor()
    cur.execute(QUERY_SQL, target_dates)
    rows = cur.fetchall()

    count = 0
    for run_id, symbol, run_date in rows:
        price_at_call = _fetch_close_price(symbol, run_date)
        days_elapsed = (today - run_date).days

        params: dict[str, Any] = {
            "research_run_id": run_id,
            "price_at_call": price_at_call,
            "price_30d": None,
            "price_60d": None,
            "price_90d": None,
            "return_30d": None,
            "return_60d": None,
            "return_90d": None,
        }

        for offset in OFFSETS:
            if days_elapsed >= offset:
                outcome_date = run_date + timedelta(days=offset)
                price_nd = _fetch_close_price(symbol, outcome_date)
                params[f"price_{offset}d"] = price_nd
                params[f"return_{offset}d"] = _compute_return(price_at_call, price_nd)

        cur.execute(UPSERT_SQL, params)
        count += 1

    conn.commit()
    print(f"Filled {count} outcomes")
    return count


if __name__ == "__main__":
    connection = _get_connection()
    try:
        fill_outcomes(connection)
    finally:
        connection.close()

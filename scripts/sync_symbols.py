"""Fetch CFD_STOCK symbols from MT5 gateway and upsert into cfd_universe table.

cfd_symbols was a roadmap artifact superseded by cfd_universe (canonical catalogue).
This script now writes to cfd_universe so the live catalogue stays up to date.
"""

from __future__ import annotations

import os
import sys

import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()

MT5_GATEWAY_URL: str = os.getenv("MT5_GATEWAY_URL", "http://10.0.0.1:8003")
SYMBOLS_ENDPOINT: str = f"{MT5_GATEWAY_URL}/api/market/symbols"


def _get_connection_string() -> str:
    """Build PostgreSQL connection string from environment variables."""
    host = os.getenv("AI_MODEL_DB_HOST", "10.0.0.5")
    port = os.getenv("AI_MODEL_DB_PORT", "30432")
    name = os.getenv("AI_MODEL_DB_NAME", "ai_model")
    user = os.getenv("AI_MODEL_DB_USER", "ai_model")
    password = os.getenv("AI_MODEL_DB_PASSWORD", "")
    return f"host={host} port={port} dbname={name} user={user} password={password}"


def sync_symbols() -> None:
    """Fetch all CFD_STOCK symbols from MT5 and upsert into cfd_universe."""
    try:
        resp = httpx.get(SYMBOLS_ENDPOINT, timeout=30.0)
        resp.raise_for_status()
    except httpx.HTTPStatusError as exc:
        print(f"Error: HTTP {exc.response.status_code} from {SYMBOLS_ENDPOINT}", file=sys.stderr)
        sys.exit(1)
    except httpx.RequestError as exc:
        print(f"Error: request failed for {SYMBOLS_ENDPOINT}: {exc}", file=sys.stderr)
        sys.exit(1)

    symbols: list[dict[str, str]] = resp.json()
    cfd_stocks = [s for s in symbols if s.get("asset_class") == "CFD_STOCK"]

    # Upsert into cfd_universe — the canonical symbol catalogue
    # mt5_name preserved from MT5 response; enrich_universe.py fills sector/market_cap later
    upsert_sql = (
        "INSERT INTO cfd_universe (symbol, mt5_name, exchange, active) "
        "VALUES (%s, %s, %s, true) "
        "ON CONFLICT (symbol) DO UPDATE SET "
        "mt5_name = EXCLUDED.mt5_name, "
        "exchange  = COALESCE(EXCLUDED.exchange, cfd_universe.exchange), "
        "active    = true"
    )

    params = [
        (s["symbol"], s.get("mt5_name", s["symbol"]), s.get("exchange"))
        for s in cfd_stocks
    ]

    conninfo = _get_connection_string()
    with psycopg.connect(conninfo) as conn:
        with conn.cursor() as cur:
            cur.executemany(upsert_sql, params)
        conn.commit()

    print(f"Synced {len(cfd_stocks)} CFD stocks to cfd_universe")


if __name__ == "__main__":
    sync_symbols()

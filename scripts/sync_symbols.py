"""Fetch CFD_STOCK symbols from MT5 gateway and upsert into cfd_symbols table."""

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
    """Fetch all CFD_STOCK symbols from MT5 and upsert into cfd_symbols."""
    # Fetch symbols from gateway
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

    # Filter to CFD_STOCK only
    cfd_stocks = [s for s in symbols if s.get("asset_class") == "CFD_STOCK"]

    # Upsert into database
    upsert_sql = (
        "INSERT INTO cfd_symbols (symbol, asset_class, last_sync) "
        "VALUES (%s, %s, now()) "
        "ON CONFLICT (symbol) DO UPDATE SET "
        "asset_class = EXCLUDED.asset_class, last_sync = now()"
    )

    params = [(s["symbol"], s["asset_class"]) for s in cfd_stocks]

    conninfo = _get_connection_string()
    with psycopg.connect(conninfo) as conn:
        with conn.cursor() as cur:
            cur.executemany(upsert_sql, params)
        conn.commit()

    print(f"Synced {len(cfd_stocks)} CFD stocks")


if __name__ == "__main__":
    sync_symbols()

"""Fetch analyst upgrades/downgrades from Finviz for a given stock symbol."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from finvizfinance.quote import finvizfinance


def fetch_analyst_actions(symbol: str) -> list[dict[str, Any]]:
    """Fetch recent analyst actions (upgrades/downgrades) for *symbol*.

    Returns a list of dicts with keys: firm, action, rating, price_target, date.
    """
    try:
        stock = finvizfinance(symbol.upper())
        outer = stock.ticker_outer_ratings()
    except Exception:
        return []

    if outer is None or (hasattr(outer, "empty") and outer.empty):
        return []

    results: list[dict[str, Any]] = []
    for _, row in outer.head(10).iterrows():
        action_raw = str(row.get("Status", "")).strip()
        action = _normalize_action(action_raw)
        results.append({
            "firm": str(row.get("Outer", "")),
            "action": action,
            "rating": str(row.get("Rating", "")),
            "price_target": str(row.get("Price", "")),
            "date": str(row.get("Date", "")),
        })

    return results


def _normalize_action(raw: str) -> str:
    """Map Finviz status strings to canonical action values."""
    lower = raw.lower()
    if "upgrade" in lower:
        return "Upgrade"
    if "downgrade" in lower:
        return "Downgrade"
    if "reiterate" in lower or "maintain" in lower:
        return "Reiterated"
    if "initiat" in lower:
        return "Reiterated"
    return "Reiterated"


def parse_args(argv: list[str] | None = None) -> str:
    parser = argparse.ArgumentParser(description="Fetch Finviz analyst actions for a symbol")
    parser.add_argument("symbol", help="Stock ticker symbol (e.g. SOFI)")
    args = parser.parse_args(argv)
    return args.symbol


def main(symbol: str | None = None) -> list[dict[str, Any]]:
    if symbol is None:
        symbol = parse_args()
    return fetch_analyst_actions(symbol)


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

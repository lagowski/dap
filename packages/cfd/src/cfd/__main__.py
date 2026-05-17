"""CLI entry point: python -m cfd.research SOFI --strategy small-cap."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys


def main() -> int:
    parser = argparse.ArgumentParser(description="CFD single-symbol research orchestrator")
    parser.add_argument("symbol", type=str, help="Stock symbol (e.g. SOFI, NVDA)")
    parser.add_argument("--strategy", type=str, default="small-cap", help="Strategy: small-cap or large-cap")
    args = parser.parse_args()

    try:
        from cfd.research import run

        result = asyncio.run(run(args.symbol.upper(), strategy=args.strategy))
        print(json.dumps(result, indent=2, default=str))
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

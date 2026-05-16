"""Smoke test: fetch fundamentals, technicals, and news concurrently for a symbol.

Usage: python scripts/test_full_fetch.py SOFI
Exit code 0 on success, 1 on any fetch failure.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

# Allow running as `python scripts/test_full_fetch.py` from repo root
sys.path.insert(0, ".")

from scripts.fetch_fundamentals import fetch_fundamentals  # noqa: E402
from scripts.fetch_technicals import fetch_technicals  # noqa: E402
from scripts.fetch_news import fetch_news  # noqa: E402


def run_full_fetch(symbol: str) -> dict:
    """Run all three fetches concurrently and return combined result dict."""
    results: dict = {}
    errors: list[str] = []

    with ThreadPoolExecutor(max_workers=3) as executor:
        fut_fundamentals = executor.submit(fetch_fundamentals, symbol)
        fut_technicals = executor.submit(fetch_technicals, symbol)
        fut_news = executor.submit(fetch_news, symbol)

        try:
            results["fundamentals"] = fut_fundamentals.result(timeout=10)
        except Exception as exc:
            errors.append(f"fundamentals: {exc}")

        try:
            results["technicals"] = fut_technicals.result(timeout=10)
        except Exception as exc:
            errors.append(f"technicals: {exc}")

        try:
            results["news"] = fut_news.result(timeout=10)
        except Exception as exc:
            errors.append(f"news: {exc}")

    if errors:
        raise RuntimeError("; ".join(errors))

    return results


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: test_full_fetch.py <SYMBOL>", file=sys.stderr)
        return 1

    symbol = sys.argv[1].upper()

    start = time.time()
    try:
        result = run_full_fetch(symbol)
    except RuntimeError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1

    elapsed = time.time() - start
    print(json.dumps(result, indent=2))
    print(f"\n--- Completed in {elapsed:.2f}s ---", file=sys.stderr)

    if elapsed > 30:
        print(f"FAIL: Total time {elapsed:.2f}s exceeds 30s limit", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())

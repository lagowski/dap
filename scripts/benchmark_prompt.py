"""Benchmark prompt variants: JSON (current) vs TOON (optimised).

Usage:
  python scripts/benchmark_prompt.py               # token counts only (no Ollama needed)
  python scripts/benchmark_prompt.py --live        # also time against local Ollama

Pulls real raw_inputs from the DB and compares:
  - JSON indent=2  (current _build_prompt)
  - TOON           (new _build_prompt_toon)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import psycopg
from dotenv import load_dotenv

load_dotenv()

# Add packages to path for local dev
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent / "packages/cfd/src"))

from cfd.research import _build_prompt, _build_prompt_toon
from cfd.prompt_toon import token_estimate


OLLAMA_URL   = os.getenv("OLLAMA_URL", "http://10.204.201.9:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e2b")
DATABASE_URL = os.getenv("DATABASE_URL", "")


def fetch_samples(n: int = 5) -> list[dict]:
    """Pull n real raw_inputs rows that have fundamentals + price history."""
    with psycopg.connect(DATABASE_URL) as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT symbol, strategy, raw_inputs
                FROM cfd_research_runs
                WHERE raw_inputs IS NOT NULL
                  AND raw_inputs ? 'fundamentals'
                  AND raw_inputs ? 'technicals'
                ORDER BY created_at DESC
                LIMIT %s
            """, (n * 3,))  # fetch more, filter below
            rows = []
            seen = set()
            for symbol, strategy, raw in cur.fetchall():
                if symbol in seen:
                    continue
                seen.add(symbol)
                rows.append({"symbol": symbol, "strategy": strategy or "small-cap", "raw": raw})
                if len(rows) >= n:
                    break
    return rows


def call_ollama(prompt: str) -> tuple[str, float]:
    """Call Ollama, return (response_text, elapsed_seconds)."""
    import httpx
    t0 = time.perf_counter()
    resp = httpx.post(
        f"{OLLAMA_URL}/api/generate",
        json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
        timeout=600.0,
    )
    elapsed = time.perf_counter() - t0
    resp.raise_for_status()
    text = resp.json().get("response", "")
    return text, elapsed


def run_benchmark(live: bool = False) -> None:
    print(f"Fetching samples from DB...")
    samples = fetch_samples(5)
    print(f"Got {len(samples)} samples: {[s['symbol'] for s in samples]}\n")

    results = []
    for s in samples:
        sym, strat, raw = s["symbol"], s["strategy"], s["raw"]

        p_json = _build_prompt(sym, strat, raw)
        p_toon = _build_prompt_toon(sym, strat, raw)

        tok_json = token_estimate(p_json)
        tok_toon = token_estimate(p_toon)
        reduction = (1 - tok_toon / tok_json) * 100 if tok_json else 0

        row = {
            "symbol":    sym,
            "tok_json":  tok_json,
            "tok_toon":  tok_toon,
            "reduction": reduction,
        }

        if live:
            print(f"  [{sym}] timing JSON prompt ({tok_json} tokens)...")
            _, t_json = call_ollama(p_json)
            print(f"  [{sym}] timing TOON prompt ({tok_toon} tokens)...")
            _, t_toon = call_ollama(p_toon)
            row["t_json"] = round(t_json, 1)
            row["t_toon"] = round(t_toon, 1)
            row["speedup"] = round(t_json / t_toon, 2) if t_toon else None

        results.append(row)

    # Summary table
    print("\n" + "="*72)
    if live:
        print(f"{'Symbol':<8} {'JSON tok':>9} {'TOON tok':>9} {'Reduction':>10} {'JSON s':>8} {'TOON s':>8} {'Speedup':>8}")
        print("-"*72)
        for r in results:
            print(f"{r['symbol']:<8} {r['tok_json']:>9} {r['tok_toon']:>9} {r['reduction']:>9.1f}%"
                  f" {r.get('t_json','-'):>8} {r.get('t_toon','-'):>8} {r.get('speedup','-'):>8}")
    else:
        print(f"{'Symbol':<8} {'JSON tok':>9} {'TOON tok':>9} {'Reduction':>10}  {'chars JSON':>11} {'chars TOON':>11}")
        print("-"*72)
        for r, s in zip(results, samples):
            p_j = _build_prompt(s['symbol'], s['strategy'], s['raw'])
            p_t = _build_prompt_toon(s['symbol'], s['strategy'], s['raw'])
            print(f"{r['symbol']:<8} {r['tok_json']:>9} {r['tok_toon']:>9} {r['reduction']:>9.1f}%"
                  f"  {len(p_j):>11,} {len(p_t):>11,}")

    avg_reduction = sum(r["reduction"] for r in results) / len(results)
    print("="*72)
    print(f"Average token reduction: {avg_reduction:.1f}%")

    if live:
        avg_speedup = sum(r.get("speedup", 1) for r in results) / len(results)
        print(f"Average speedup:         {avg_speedup:.2f}x")

    # Print one example of each prompt for visual inspection
    s0 = samples[0]
    print(f"\n--- JSON prompt sample ({s0['symbol']}) ---")
    print(_build_prompt(s0['symbol'], s0['strategy'], s0['raw'])[:800])
    print("\n--- TOON prompt sample ---")
    print(_build_prompt_toon(s0['symbol'], s0['strategy'], s0['raw'])[:800])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Time against Ollama (slow)")
    args = parser.parse_args()
    run_benchmark(live=args.live)

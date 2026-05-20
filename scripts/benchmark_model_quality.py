"""benchmark_model_quality.py — Compare model reasoning quality vs Claude gold standard.

Tests each model on 3 real symbols with varying data coverage:
  - AMD:  full data, large-cap
  - SOFI: small-cap, negative EPS (cap rule triggers)
  - NWE:  utility, limited news, moderate fundamentals

Scores each response on:
  1. JSON validity
  2. Number citation (does rationale mention specific values from data?)
  3. Cap compliance (fundamentals score <= cap when triggered)
  4. Decision coherence (score and decision agree)

Prompt formats (--prompt-format):
  toon          P1 — compact TOON notation, ~300 tokens
  toon_rubric   P2 — TOON + explicit scoring anchors (default)
  json          P3 — json.dumps(raw_inputs, indent=2), ~865 tokens
  multipass     P4 — 3 separate focused calls
  prose         P5 — natural language paragraph

Context enrichment (--context):
  current       C1 — fund+tech+news (baseline)
  earnings      C2 — + earnings calendar
  reddit        C3 — + Reddit sentiment score
  analyst       C4 — + analyst upgrades (Finviz)
  macro         C5 — + macro context (Fed/CPI dates)

Usage:
  python scripts/benchmark_model_quality.py
  python scripts/benchmark_model_quality.py --models qwen2.5:3b,mistral:7b
  python scripts/benchmark_model_quality.py --prompt-format toon_rubric --context reddit
  python scripts/benchmark_model_quality.py --output results.json
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import io
import json
import os
import re
import sys
import time
from dotenv import load_dotenv

load_dotenv()
sys.path.insert(0, str(__import__("pathlib").Path(__file__).parent.parent / "packages/cfd/src"))

import httpx
from scripts.fetch_fundamentals import fetch_fundamentals
from scripts.fetch_technicals import fetch_technicals
from cfd.research import _build_prompt_toon

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")

# Claude gold standard answers (from live test 2026-05-19)
CLAUDE_GOLD = {
    "AMD": {
        "fundamentals": 0.55, "technicals": 0.70, "decision": "PASS",
        "rationale_keywords": ["PE", "valuation", "RSI", "oversold", "revenue"],
    }
}

TEST_SYMBOLS = ["AMD", "SOFI", "NWE"]

DEFAULT_MODELS = [
    "qwen2.5:3b",
    "qwen2.5:7b",
    "mistral:7b",
    "llama3.1:8b",
    "phi3.5",
]


async def call_model(model: str, prompt: str, timeout: float = 120.0) -> tuple[str, float]:
    t0 = time.perf_counter()
    async with httpx.AsyncClient() as c:
        r = await asyncio.wait_for(
            c.post(f"{OLLAMA_URL}/api/generate",
                   json={"model": model, "prompt": prompt, "stream": False},
                   timeout=None),
            timeout=timeout
        )
    elapsed = time.perf_counter() - t0
    return r.json().get("response", ""), elapsed


def extract_json(text: str) -> dict | None:
    stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    m = re.search(r"\{.*\}", stripped, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def score_response(symbol: str, raw_text: str, data: dict) -> dict:
    """Score response quality on 4 axes, each 0-1."""
    result = {
        "valid_json": 0,
        "cites_numbers": 0,
        "cap_compliant": 1,  # assume compliant unless triggered
        "decision_coherent": 0,
        "raw_decision": "?",
        "composite_score": None,
        "rationale": "",
        "elapsed": 0,
    }

    parsed = extract_json(raw_text)
    if parsed is None:
        return result

    result["valid_json"] = 1

    dims = ["fundamentals", "news_sentiment", "sector_momentum", "technicals", "risk"]
    scores = {d: float(parsed.get(d, 0)) for d in dims}
    composite = (scores["fundamentals"] * 0.30 + scores["news_sentiment"] * 0.20 +
                 scores["sector_momentum"] * 0.20 + scores["technicals"] * 0.20 +
                 scores["risk"] * 0.10)
    result["composite_score"] = round(composite, 3)
    result["raw_decision"] = parsed.get("decision", "?")
    result["rationale"] = parsed.get("rationale", "")

    # Number citation: does rationale mention at least 2 specific numbers from the data?
    rationale = result["rationale"].lower()
    fund = data.get("fundamentals") or {}
    tech = data.get("technicals") or {}
    cited = 0
    for val in [fund.get("eps"), fund.get("pe_ratio"), fund.get("revenue_growth_yoy"),
                tech.get("rsi_14"), tech.get("pct_change_60d")]:
        if val is None:
            continue
        # Check if a number close to this value appears in rationale
        val_str = str(round(float(val), 1))
        if val_str in rationale or val_str.replace("-", "") in rationale:
            cited += 1
    result["cites_numbers"] = min(1.0, cited / 2)

    # Cap compliance: if EPS < 0, fundamentals must be <= 0.35
    eps = fund.get("eps")
    if eps is not None and eps < 0 and scores["fundamentals"] > 0.35:
        result["cap_compliant"] = 0

    # Decision coherence: score and decision broadly agree
    decision = result["raw_decision"].upper()
    if decision == "BUY" and composite >= 0.60:
        result["decision_coherent"] = 1
    elif decision in ("PASS", "HOLD") and composite < 0.70:
        result["decision_coherent"] = 1
    elif decision not in ("BUY", "PASS", "HOLD", "REDUCE"):
        result["decision_coherent"] = 0
    else:
        result["decision_coherent"] = 0.5

    return result


def format_results_csv(all_results: dict, prompt_format: str, context: str) -> str:
    """Format results as CSV string."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "model", "prompt_format", "context", "symbol",
        "valid_json", "cites_numbers", "cap_compliant", "decision_coherent",
        "composite_score", "raw_decision", "elapsed_s", "quality",
    ])
    for model, sym_results in sorted(all_results.items()):
        for sym, r in sorted(sym_results.items()):
            vj, cn, cap, coh = r["valid_json"], r["cites_numbers"], r["cap_compliant"], r["decision_coherent"]
            quality = round((vj * 0.30 + cn * 0.35 + cap * 0.15 + coh * 0.20) * 10, 1)
            writer.writerow([
                model, prompt_format, context, sym,
                r["valid_json"], r["cites_numbers"], r["cap_compliant"], r["decision_coherent"],
                r["composite_score"], r["raw_decision"], r["elapsed"], quality,
            ])
    return buf.getvalue()


def format_results_json(all_results: dict, prompt_format: str, context: str) -> str:
    """Format results as JSON string."""
    rows = []
    for model, sym_results in sorted(all_results.items()):
        for sym, r in sorted(sym_results.items()):
            vj, cn, cap, coh = r["valid_json"], r["cites_numbers"], r["cap_compliant"], r["decision_coherent"]
            quality = round((vj * 0.30 + cn * 0.35 + cap * 0.15 + coh * 0.20) * 10, 1)
            rows.append({
                "model": model,
                "prompt_format": prompt_format,
                "context": context,
                "symbol": sym,
                "valid_json": vj,
                "cites_numbers": cn,
                "cap_compliant": cap,
                "decision_coherent": coh,
                "composite_score": r["composite_score"],
                "raw_decision": r["raw_decision"],
                "elapsed_s": r["elapsed"],
                "quality": quality,
            })
    return json.dumps(rows, indent=2)


async def benchmark_model(model: str, symbols_data: dict) -> dict:
    results = {}
    for symbol, (prompt, raw_inputs) in symbols_data.items():
        print(f"  [{model}] {symbol}...", end="", flush=True)
        try:
            text, elapsed = await call_model(model, prompt)
            scores = score_response(symbol, text, raw_inputs)
            scores["elapsed"] = round(elapsed, 1)
            print(f" {elapsed:.1f}s  JSON={'✓' if scores['valid_json'] else '✗'}  "
                  f"score={scores['composite_score']}  rationale={scores['rationale'][:60]}")
        except Exception as e:
            scores = {"valid_json": 0, "cites_numbers": 0, "cap_compliant": 1,
                      "decision_coherent": 0, "composite_score": None,
                      "raw_decision": "ERR", "rationale": str(e)[:60], "elapsed": 0}
            print(f" ERROR: {e}")
        results[symbol] = scores
    return results


def print_summary(all_results: dict) -> None:
    print(f"\n{'='*80}")
    print(f"{'Model':<20} {'Valid JSON':>10} {'Cites #s':>10} {'Cap OK':>8} {'Coherent':>10} {'Quality':>9}")
    print("-" * 80)
    for model, sym_results in sorted(all_results.items()):
        n = len(sym_results)
        if n == 0:
            continue
        vj  = sum(r["valid_json"] for r in sym_results.values()) / n
        cn  = sum(r["cites_numbers"] for r in sym_results.values()) / n
        cap = sum(r["cap_compliant"] for r in sym_results.values()) / n
        coh = sum(r["decision_coherent"] for r in sym_results.values()) / n
        quality = round((vj * 0.30 + cn * 0.35 + cap * 0.15 + coh * 0.20) * 10, 1)
        avg_s = sum(r["elapsed"] for r in sym_results.values()) / n
        print(f"{model:<20} {vj:>10.0%} {cn:>10.0%} {cap:>8.0%} {coh:>10.0%} {quality:>7.1f}/10  ({avg_s:.0f}s avg)")
    print("=" * 80)
    print("Quality = valid_json×0.30 + cites_numbers×0.35 + cap_compliant×0.15 + coherent×0.20")


async def main(
    models: list[str],
    *,
    prompt_format: str = "toon_rubric",
    context: str = "current",
    output: str | None = None,
) -> None:
    print(f"Fetching symbol data... (prompt_format={prompt_format}, context={context})")
    os.environ.setdefault("DATABASE_URL", "postgresql://ai_model:q%23cCjmI5Tu3B@10.0.0.5:30432/ai_model")
    os.environ.setdefault("MT5_GATEWAY_URL", "http://10.0.0.1:8001")

    use_reddit = context in ("reddit",) or os.getenv("WITH_REDDIT", "0") == "1"
    if use_reddit:
        from scripts.fetch_news_sentiment import fetch_news_sentiment

    symbols_data = {}
    for sym in TEST_SYMBOLS:
        try:
            fund = fetch_fundamentals(sym)
            tech = fetch_technicals(sym)
            sentiment = fetch_news_sentiment(sym) if use_reddit else {}
            raw = {"fundamentals": fund, "technicals": tech, "news": [], "sentiment": sentiment, "sector": {}}
            prompt = _build_prompt_toon(sym, "small-cap", raw,
                                        prompt_format=prompt_format,
                                        context_enrichment=context)
            symbols_data[sym] = (prompt, raw)
            sent_info = f"  sentiment={sentiment.get('score','—')} ({sentiment.get('articles',0)} articles)" if use_reddit else ""
            print(f"  {sym}: {len(prompt)//4} tokens  EPS={fund.get('eps')}  RSI={round(tech.get('rsi_14',0),1) if tech.get('rsi_14') else 'null'}{sent_info}")
        except Exception as e:
            print(f"  {sym}: fetch failed — {e}")

    print(f"\nRunning quality benchmark across {len(models)} models × {len(symbols_data)} symbols\n")

    all_results = {}
    run_multipass = "multipass" in models
    ollama_models = [m for m in models if m != "multipass"]

    for model in ollama_models:
        print(f"\n--- {model} ---")
        all_results[model] = await benchmark_model(model, symbols_data)

    # Also test multipass if requested
    if run_multipass:
        print(f"\n--- multipass (qwen2.5:3b, 3 calls) ---")
        os.environ["OLLAMA_MODEL"] = "qwen2.5:3b"
        from scripts.score_and_decide import score_and_decide_multipass
        mp_results = {}
        for sym, (_, raw) in symbols_data.items():
            print(f"  [multipass] {sym}...", end="", flush=True)
            t0 = time.perf_counter()
            try:
                result = await score_and_decide_multipass(raw, strategy="small-cap")
                elapsed = time.perf_counter() - t0
                validated = result.get("validated")
                scores = score_response(sym, result.get("response", ""), raw)
                if validated:
                    composite = (validated.fundamentals*0.30 + validated.news_sentiment*0.20 +
                                 validated.sector_momentum*0.20 + validated.technicals*0.20 +
                                 validated.risk*0.10)
                    scores["composite_score"] = round(composite, 3)
                    scores["valid_json"] = 1
                    scores["rationale"] = validated.rationale
                scores["elapsed"] = round(elapsed, 1)
                print(f" {elapsed:.1f}s  JSON={'✓' if scores['valid_json'] else '✗'}  "
                      f"score={scores['composite_score']}  {scores['rationale'][:60]}")
            except Exception as e:
                scores = {"valid_json": 0, "cites_numbers": 0, "cap_compliant": 1,
                          "decision_coherent": 0, "composite_score": None,
                          "raw_decision": "ERR", "rationale": str(e)[:60], "elapsed": 0}
                print(f" ERROR: {e}")
            mp_results[sym] = scores
        all_results["multipass"] = mp_results

    print_summary(all_results)

    # Structured output
    if output:
        if output.endswith(".json"):
            content = format_results_json(all_results, prompt_format, context)
        else:
            content = format_results_csv(all_results, prompt_format, context)
        with open(output, "w") as f:
            f.write(content)
        print(f"\nResults written to {output}")


VALID_PROMPT_FORMATS = ("toon", "toon_rubric", "json", "multipass", "prose")
VALID_CONTEXTS = ("current", "earnings", "reddit", "analyst", "macro")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Benchmark model scoring quality")
    parser.add_argument("--models", default=",".join(DEFAULT_MODELS),
                        help="Comma-separated model list")
    parser.add_argument("--prompt-format", default="toon_rubric",
                        choices=VALID_PROMPT_FORMATS,
                        help="Prompt format variant (P1-P5)")
    parser.add_argument("--context", default="current",
                        choices=VALID_CONTEXTS,
                        help="Context enrichment level (C1-C5)")
    parser.add_argument("--output", default=None,
                        help="Output file path (.json or .csv)")
    args = parser.parse_args()
    asyncio.run(main(
        args.models.split(","),
        prompt_format=args.prompt_format,
        context=args.context,
        output=args.output,
    ))

"""Single-symbol research orchestrator — BUY/PASS cycle via asyncio.gather."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

CLAUDE_P_URL = os.getenv("CLAUDE_P_URL", "http://localhost:8080")
FETCH_TIMEOUT = int(os.getenv("FETCH_TIMEOUT_SECONDS", "10"))


async def _wrap_fetch(name: str, func, *args, **kwargs) -> tuple[str, dict | list | None]:
    """Run a sync fetch function in a thread with timeout and graceful failure."""
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(func, *args, **kwargs),
            timeout=FETCH_TIMEOUT,
        )
        return name, result
    except Exception as exc:
        logger.warning("Fetch %s failed: %s", name, exc)
        return name, None


async def run(symbol: str, strategy: str = "small-cap") -> dict[str, Any]:
    """Run a complete BUY/PASS research cycle for *symbol*.

    Returns a dict with keys: run_id, symbol, strategy, decision, score, raw_inputs.
    """
    from scripts.fetch_fundamentals import fetch_fundamentals
    from scripts.fetch_technicals import fetch_technicals
    from scripts.fetch_news import fetch_news
    from scripts.fetch_news_sentiment import fetch_news_sentiment
    from scripts.fetch_sector import fetch_sector
    from scripts.score_and_decide import score_and_decide
    from scripts.write_report import write_report, insert_research_run, generate_report_md, derive_confidence

    # 1. Parallel fetch
    results = await asyncio.gather(
        _wrap_fetch("fundamentals", fetch_fundamentals, symbol),
        _wrap_fetch("technicals", fetch_technicals, symbol),
        _wrap_fetch("news", fetch_news, symbol),
        _wrap_fetch("sentiment", fetch_news_sentiment, symbol),
        _wrap_fetch("sector", fetch_sector, symbol),
        return_exceptions=False,
    )

    raw_inputs: dict[str, Any] = {}
    for name, data in results:
        if data is not None:
            raw_inputs[name] = data

    if not raw_inputs:
        raise RuntimeError(f"All fetches failed for {symbol} — cannot score")

    # 2. Build prompt and score
    prompt = _build_prompt(symbol, strategy, raw_inputs)

    if strategy == "large-cap":
        score_result = await _call_claude_p(prompt)
    else:
        score_result = await score_and_decide(prompt)

    # Parse LLM response
    decision, score = _parse_score_response(score_result["response"])

    # 3. Persist
    run_id = str(uuid.uuid4())
    full_data = {
        "symbol": symbol,
        "strategy": strategy,
        "score": score,
        "decision": decision,
        "rationale": score_result["response"],
        "fundamentals": raw_inputs.get("fundamentals"),
        "technicals": raw_inputs.get("technicals"),
        "news": raw_inputs.get("news"),
        "sector": raw_inputs.get("sector"),
        "dap_run_id": run_id,
    }

    try:
        confidence = derive_confidence(score)
        report_md = generate_report_md(full_data)
        insert_research_run(data=full_data, run_id=run_id, report_md=report_md, confidence=confidence)
    except Exception as exc:
        logger.warning("DB write failed: %s", exc)

    # Human gate: notify trader on BUY decisions
    if decision == "BUY":
        try:
            from cfd.telegram import notify_human_gate

            gate_data = {
                "decision": decision,
                "score": score,
                "confidence": confidence if "confidence" in dir() else "MEDIUM",
                "rationale": score_result["response"],
                "fundamentals": raw_inputs.get("fundamentals", {}),
                "technicals": raw_inputs.get("technicals", {}),
                "news": raw_inputs.get("news", {}),
                "sector": raw_inputs.get("sector", {}),
                "risk": raw_inputs.get("risk", {}),
            }
            await notify_human_gate(run_id, symbol, gate_data)
        except Exception as exc:
            logger.warning("Human gate notification failed: %s", exc)

    return {
        "run_id": run_id,
        "symbol": symbol,
        "strategy": strategy,
        "decision": decision,
        "score": score,
        "raw_inputs": raw_inputs,
        "llm_provider": score_result.get("llm_provider", "claude-p" if strategy == "large-cap" else "unknown"),
    }


def _build_prompt(symbol: str, strategy: str, raw_inputs: dict) -> str:
    """Build the scoring prompt from aggregated fetch data."""
    return (
        f"Analyze {symbol} for a {strategy} strategy.\n\n"
        f"Data:\n{json.dumps(raw_inputs, indent=2, default=str)}\n\n"
        "Respond with JSON: {\"decision\": \"BUY\" or \"PASS\", \"score\": 0.0-1.0, \"rationale\": \"...\"}"
    )


def _parse_score_response(response_text: str) -> tuple[str, float]:
    """Extract decision and score from LLM response text."""
    try:
        data = json.loads(response_text)
        decision = data.get("decision", "PASS")
        score = float(data.get("score", 0.0))
    except (json.JSONDecodeError, ValueError, TypeError):
        decision = "PASS"
        score = 0.0
    return decision, score


async def _call_claude_p(prompt: str) -> dict:
    """Route LLM call through claude-p bridge for large-cap strategy."""
    url = os.getenv("CLAUDE_P_URL", "http://localhost:8080")
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{url}/v1/chat/completions",
            json={
                "model": "claude-p",
                "messages": [{"role": "user", "content": prompt}],
            },
            timeout=120.0,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return {"llm_provider": "claude-p", "response": content}

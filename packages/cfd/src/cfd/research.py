"""Single-symbol research orchestrator — BUY/PASS cycle via asyncio.gather."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

CLAUDE_P_URL = os.getenv("CLAUDE_P_URL", "http://localhost:8080")
FETCH_TIMEOUT = int(os.getenv("FETCH_TIMEOUT_SECONDS", "10"))


async def _wrap_fetch(name: str, func, *args, **kwargs) -> tuple[str, dict | list | None]:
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
    """Run a complete BUY/PASS research cycle for *symbol*."""
    from scripts.fetch_fundamentals import fetch_fundamentals
    from scripts.fetch_technicals import fetch_technicals
    from scripts.fetch_news import fetch_news
    from scripts.fetch_news_sentiment import fetch_news_sentiment
    from scripts.fetch_sector import fetch_sector
    from scripts.fetch_yahoo_news import fetch_yahoo_news
    from scripts.fetch_analyst_actions import fetch_analyst_actions
    from scripts.fetch_macro_calendar import fetch_macro_calendar
    from scripts.fetch_marketwatch_news import fetch_marketwatch_news
    from scripts.fetch_market_events import fetch_market_events
    from scripts.score_and_decide import score_and_decide
    from scripts.write_report import insert_research_run, generate_report_md, derive_confidence

    # 1. Parallel fetch
    results = await asyncio.gather(
        _wrap_fetch("fundamentals", fetch_fundamentals, symbol),
        _wrap_fetch("technicals", fetch_technicals, symbol),
        _wrap_fetch("news", fetch_news, symbol),
        _wrap_fetch("sentiment", fetch_news_sentiment, symbol),
        _wrap_fetch("sector", fetch_sector, symbol),
        _wrap_fetch("yahoo_news", fetch_yahoo_news, symbol),
        _wrap_fetch("analyst_actions", fetch_analyst_actions, symbol),
        _wrap_fetch("macro_context", fetch_macro_calendar),
        _wrap_fetch("marketwatch_news", fetch_marketwatch_news, symbol),
        _wrap_fetch("market_signal", fetch_market_events),
    )

    raw_inputs: dict[str, Any] = {}
    for name, data in results:
        if data is not None:
            raw_inputs[name] = data

    # Merge Yahoo + MarketWatch news into the main news list for unified headline context
    yahoo_news = raw_inputs.pop("yahoo_news", None)
    if yahoo_news:
        existing_news = raw_inputs.get("news") or []
        raw_inputs["news"] = existing_news + yahoo_news

    marketwatch_news = raw_inputs.pop("marketwatch_news", None)
    if marketwatch_news:
        existing_news = raw_inputs.get("news") or []
        raw_inputs["news"] = existing_news + marketwatch_news

    if not raw_inputs:
        raise RuntimeError(f"All fetches failed for {symbol}")

    # 2. Score — multipass (3 focused calls) or single-pass TOON/JSON
    scoring_mode = os.getenv("SCORING_MODE", "toon").lower()
    if scoring_mode == "multipass":
        from scripts.score_and_decide import score_and_decide_multipass
        score_result = await score_and_decide_multipass(raw_inputs, strategy=strategy)
    else:
        use_toon = scoring_mode != "json"
        pf = os.getenv("PROMPT_FORMAT", "toon_rubric") if use_toon else "json"
        ce = os.getenv("CONTEXT_ENRICHMENT", "current")
        prompt = _build_prompt_toon(symbol, strategy, raw_inputs, prompt_format=pf, context_enrichment=ce) if use_toon else _build_prompt(symbol, strategy, raw_inputs)
        score_result = await score_and_decide(prompt, strategy=strategy)

    # 3. Extract scores — use validated ScoreOutput when available
    validated = score_result.get("validated")
    fund_data = raw_inputs.get("fundamentals") or {}
    if validated is not None:
        # ScoreOutput Pydantic model — extract all 5 dimensions
        decision  = str(validated.decision).upper()
        fund_score    = _fundamentals_cap(validated.fundamentals, fund_data)
        news_score    = validated.news_sentiment
        sector_score  = validated.sector_momentum
        tech_score    = validated.technicals
        risk_score    = validated.risk
        if fund_score != validated.fundamentals:
            logger.info(
                "%s fundamentals capped %.3f→%.3f (eps=%s rev_growth=%s)",
                symbol, validated.fundamentals, fund_score,
                fund_data.get("eps"), fund_data.get("revenue_growth_yoy"),
            )
        score     = (fund_score * 0.30 + news_score * 0.20 +
                     sector_score * 0.20 + tech_score * 0.20 +
                     risk_score * 0.10)
        rationale     = validated.rationale
        logger.info("%s scored by %s: %s %.2f", symbol, score_result.get("llm_provider"), decision, score)
    else:
        # Fallback: try to extract from raw response text
        decision, score, fund_score, news_score, sector_score, tech_score, risk_score, rationale = (
            _parse_raw_response(score_result.get("response", ""))
        )
        fund_score = _fundamentals_cap(fund_score, fund_data)
        score = (fund_score * 0.30 + news_score * 0.20 +
                 sector_score * 0.20 + tech_score * 0.20 +
                 risk_score * 0.10)
        logger.warning("%s validation failed — fallback parse: %s %.2f", symbol, decision, score)

    # Decision derived from score — overrides LLM label for consistency.
    # Prevents 0.64 PASS appearing above 0.61 HOLD (LLM is asked to label
    # but its label can contradict the numeric score).
    threshold = 0.70 if strategy == "large-cap" else 0.65
    if score >= threshold:
        decision = "BUY"
    elif score >= 0.50:
        decision = "HOLD"
    else:
        decision = "PASS"

    # 4. Persist
    run_id = str(uuid.uuid4())
    full_data = {
        "symbol": symbol,
        "strategy": strategy,
        "score": round(score, 3),
        "decision": decision,
        "confidence": derive_confidence(score),
        "rationale": rationale,
        "fundamentals": fund_score,
        "news_sentiment": news_score,
        "sector_momentum": sector_score,
        "technicals": tech_score,
        "risk": risk_score,
        "raw_inputs": raw_inputs,
        "dap_run_id": run_id,
        "llm_provider": score_result.get("llm_provider", ""),
    }

    try:
        report_md = generate_report_md(full_data)
        insert_research_run(data=full_data, run_id=run_id, report_md=report_md,
                            confidence=full_data["confidence"])
    except Exception as exc:
        logger.warning("DB write failed: %s", exc)

    if decision == "BUY":
        try:
            from cfd.telegram import notify_human_gate
            await notify_human_gate(run_id, symbol, full_data)
        except Exception as exc:
            logger.warning("Human gate failed: %s", exc)

    return {
        "run_id": run_id,
        "symbol": symbol,
        "strategy": strategy,
        "decision": decision,
        "score": round(score, 3),
        "fundamentals": fund_score,
        "news_sentiment": news_score,
        "sector_momentum": sector_score,
        "technicals": tech_score,
        "risk": risk_score,
        "raw_inputs": raw_inputs,
        "llm_provider": full_data["llm_provider"],
    }



def _fundamentals_cap(fund_score: float, fund_data: dict) -> float:
    """Hard-cap fundamentals score based on objective financial signals.

    Applied both inside the prompt (as instructions to the LLM) and here
    post-LLM so Gemma4 hallucinations like fundamentals=1.00 on a loss-making
    company are corrected before the composite score is computed.

    Rules are additive — the lowest applicable cap wins.
    """
    eps           = fund_data.get("eps")
    rev_growth    = fund_data.get("revenue_growth_yoy")
    profit_margin = fund_data.get("profit_margin")
    fcf           = fund_data.get("free_cash_flow")
    debt_equity   = fund_data.get("debt_equity")

    cap = 1.0  # start with no cap

    # Negative earnings
    if eps is not None and eps < 0:
        cap = min(cap, 0.35)

    # Negative profit margin (gross loss)
    if profit_margin is not None and profit_margin < 0:
        cap = min(cap, 0.40)

    # Revenue decline bands
    if rev_growth is not None:
        if rev_growth < -0.20:
            cap = min(cap, 0.35)
        elif rev_growth < -0.10:
            cap = min(cap, 0.50)

    # Burning cash with no profitability signal
    if fcf is not None and fcf < 0 and (eps is None or eps < 0):
        cap = min(cap, 0.30)

    # No EPS data at all — can't confirm profitability
    if eps is None:
        cap = min(cap, 0.55)

    # High leverage without positive earnings
    if debt_equity is not None and debt_equity > 200 and (eps is None or eps <= 0):
        cap = min(cap, 0.40)

    return round(min(fund_score, cap), 4)


def _build_prompt_toon(
    symbol: str,
    strategy: str,
    raw_inputs: dict,
    *,
    prompt_format: str = "toon_rubric",
    context_enrichment: str = "current",
) -> str:
    """Build scoring prompt in the requested format variant.

    Args:
        prompt_format: One of "toon", "toon_rubric" (default), "json",
            "multipass", "prose".  Maps to experiment IDs P1–P5.
        context_enrichment: One of "current" (C1), "earnings" (C2),
            "reddit" (C3), "analyst" (C4), "macro" (C5).  Controls
            which optional data dimensions are included in the prompt.
    """
    from cfd.prompt_toon import encode_raw_inputs  # local import avoids circular

    # --- context enrichment filtering (C1–C5) --------------------------------
    # Start from a copy so callers aren't affected.
    ri = dict(raw_inputs)
    if context_enrichment == "current":
        # C1: baseline — strip optional enrichments if present
        ri.pop("analyst_actions", None)
        ri.pop("macro_context", None)
    elif context_enrichment == "earnings":
        # C2: + earnings calendar (kept in macro_context)
        ri.pop("analyst_actions", None)
    elif context_enrichment == "reddit":
        # C3: + reddit sentiment (already in sentiment key) — strip others
        ri.pop("analyst_actions", None)
        ri.pop("macro_context", None)
    elif context_enrichment == "analyst":
        # C4: + analyst upgrades
        ri.pop("macro_context", None)
    elif context_enrichment == "macro":
        # C5: + macro context — keep everything
        pass

    # --- dispatch on prompt_format --------------------------------------------
    if prompt_format == "json":
        return _build_prompt(symbol, strategy, ri)

    if prompt_format == "prose":
        return _build_prompt_prose(symbol, strategy, ri)

    # toon or toon_rubric — fall through to existing TOON logic
    threshold = 0.70 if strategy == "large-cap" else 0.65
    fund = ri.get("fundamentals") or {}
    market_cap = fund.get("market_cap") or 0

    strategy_note = ""
    if strategy == "small-cap" and market_cap > 50_000_000_000:
        strategy_note = (
            f"\n⚠️ STRATEGY MISMATCH: {symbol} market_cap=${market_cap/1e9:.0f}B"
            " is LARGE/MEGA-CAP. Apply 0.15 valuation penalty to fundamentals. "
            "Risk should reflect limited upside vs smaller alternatives.\n"
        )

    eps           = fund.get("eps")
    rev_growth    = fund.get("revenue_growth_yoy")
    profit_margin = fund.get("profit_margin")
    fcf           = fund.get("free_cash_flow")
    debt_equity   = fund.get("debt_equity")

    # P1 (toon) omits rubric lines and scoring rubric; P2 (toon_rubric) includes them
    rubric_lines: list[str] = []
    if prompt_format == "toon_rubric":
        if eps is not None and eps < 0:
            rubric_lines.append(f"• EPS negative ({eps:.2f}) → fundamentals ≤ 0.35")
        if profit_margin is not None and profit_margin < 0:
            rubric_lines.append(f"• Profit margin negative ({profit_margin:.1%}) → fundamentals ≤ 0.40")
        if rev_growth is not None and rev_growth < -0.10:
            cap = 0.35 if rev_growth < -0.20 else 0.50
            rubric_lines.append(f"• Revenue declined {rev_growth:.1%} → fundamentals ≤ {cap}")
        if fcf is not None and fcf < 0 and (eps is None or eps < 0):
            rubric_lines.append("• Negative FCF + no positive EPS → fundamentals ≤ 0.30")
        if eps is None:
            rubric_lines.append("• EPS unavailable → fundamentals ≤ 0.55")
        if debt_equity is not None and debt_equity > 200 and (eps is None or eps <= 0):
            rubric_lines.append(f"• D/E={debt_equity:.0f}% no earnings → fundamentals ≤ 0.40")

    fundamentals_rules = ""
    if rubric_lines:
        fundamentals_rules = "\n⚠️ CAPS (mandatory):\n" + "\n".join(rubric_lines) + "\n"

    toon_data = encode_raw_inputs(ri)

    scoring_rubric = ""
    if prompt_format == "toon_rubric":
        scoring_rubric = """
Domain context (use to calibrate scores):
  PE<15=cheap  PE 15-30=fair  PE 30-60=premium(ok if growth>20%)  PE>80=expensive  PE>150=extreme
  Tech/AI PE up to 150 acceptable if revenue_growth>30% (PEG=PE/growth<1.5 = undervalued)
  Utilities: PE 12-18 normal, D/E 100-200% NORMAL (not a red flag)
  revenue_growth>50%=exceptional  20-50%=high  5-20%=solid  <0%=declining
  RSI<30=oversold(buy signal)  30-50=neutral/bearish  50-70=bullish  >70=overbought

Scoring rubric — apply these adjustments to calibrate your scores:
TECHNICALS (base 0.50):
  RSI<30 +0.25(oversold)  RSI>70 -0.25(overbought)  RSI 30-50 -0.05  RSI 50-70 +0.05
  pct_60d>+15% +0.10  pct_60d<-15% -0.15
  vs_50sma>+5% +0.10  vs_50sma<-5% -0.10
FUNDAMENTALS (base 0.50) — check sector context above before applying PE penalty:
  PE<15 +0.20  PE 15-30 +0.05  PE 30-60 -0.05  PE 60-100 -0.15  PE>100 -0.20 (unless PEG<1.5)
  revenue_growth>+30% +0.20  revenue_growth>+20% +0.15  revenue_growth>+5% +0.05  <-10% -0.20
  profit_margin>20% +0.10  profit_margin>10% +0.05  profit_margin<0% -0.20
NEWS SENTIMENT (base 0.40):
  3+ positive headlines +0.20  1-2 positive +0.10  0 headlines = 0.40  negative -0.20
  Reddit articles>10 +0.10 (high retail attention)  articles 3-10 +0.05  articles=0 = neutral
  Analyst upgrade +0.10  Analyst downgrade -0.15  Multiple upgrades +0.15
  High-impact macro event within 7 days: +0.05 if supportive, -0.10 if restrictive (rate hike)
Clamp all scores to [0.0, 1.0] after adjustments."""

    return (
        f"Score {symbol} ({strategy}) for CFD. "
        f"Weights: fund×0.30 news×0.20 sector×0.20 tech×0.20 risk×0.10. "
        f"BUY≥{threshold}."
        f"{strategy_note}{fundamentals_rules}"
        f"{scoring_rubric}\n"
        f"Data:\n{toon_data}\n"
        "In your rationale cite specific numbers from the data above (e.g. RSI, EPS, PE, revenue growth, price change).\n"
        "Return ONLY JSON:\n"
        '{"fundamentals":0.0,"news_sentiment":0.0,"sector_momentum":0.0,'
        '"technicals":0.0,"risk":0.0,'
        '"decision":"BUY or PASS or HOLD","rationale":"2-3 sentences citing specific data values",'
        '"key_risks":["r1"],"key_catalysts":["c1"]}'
    )


def _build_prompt_prose(symbol: str, strategy: str, raw_inputs: dict) -> str:
    """P5 — prose summary format: converts data into a natural language paragraph."""
    fund = raw_inputs.get("fundamentals") or {}
    tech = raw_inputs.get("technicals") or {}
    news = raw_inputs.get("news") or []
    sentiment = raw_inputs.get("sentiment") or {}
    sector = raw_inputs.get("sector") or {}

    threshold = 0.70 if strategy == "large-cap" else 0.65

    headlines = "; ".join(n.get("headline", "") for n in news[:5]) or "no recent headlines"

    paragraph = (
        f"{symbol} is evaluated under a {strategy} CFD strategy. "
        f"Fundamentals: EPS is {fund.get('eps', 'unknown')}, "
        f"PE ratio is {fund.get('pe_ratio', 'unknown')}, "
        f"revenue growth YoY is {fund.get('revenue_growth_yoy', 'unknown')}, "
        f"and profit margin is {fund.get('profit_margin', 'unknown')}. "
        f"Technicals: RSI(14) is {tech.get('rsi_14', 'unknown')}, "
        f"60-day price change is {tech.get('pct_change_60d', 'unknown')}%, "
        f"price vs 50-day SMA is {tech.get('price_vs_50sma', 'unknown')}%. "
        f"News: {headlines}. "
        f"Sector ETF 30d return: {sector.get('etf_return_30d', 'unknown')}. "
        f"Sentiment score: {sentiment.get('score', 'unknown')}."
    )

    return (
        f"Score {symbol} ({strategy}) for CFD trading. "
        f"Weights: fundamentals×0.30 + news_sentiment×0.20 + sector_momentum×0.20 "
        f"+ technicals×0.20 + risk×0.10. BUY threshold≥{threshold}.\n\n"
        f"{paragraph}\n\n"
        "Cite specific numbers in your rationale.\n"
        "Return ONLY JSON:\n"
        '{"fundamentals":0.0,"news_sentiment":0.0,"sector_momentum":0.0,'
        '"technicals":0.0,"risk":0.0,'
        '"decision":"BUY or PASS or HOLD","rationale":"2-3 sentences citing specific data values",'
        '"key_risks":["r1"],"key_catalysts":["c1"]}'
    )


def _build_prompt(symbol: str, strategy: str, raw_inputs: dict) -> str:
    """Build scoring prompt with strategy fit check, 60d price trend, 5-dimension schema."""
    threshold = 0.70 if strategy == "large-cap" else 0.65

    # Strategy fit warning — tells LLM when market_cap mismatches mandate
    fund = raw_inputs.get("fundamentals") or {}
    market_cap = fund.get("market_cap") or 0
    strategy_note = ""
    if strategy == "small-cap" and market_cap > 50_000_000_000:
        strategy_note = (
            "\n⚠️ STRATEGY MISMATCH: " + symbol +
            f" market_cap=${market_cap / 1e9:.0f}B is LARGE/MEGA-CAP vs small-cap mandate. "
            "Apply 0.15 valuation penalty to fundamentals score. "
            "Risk should reflect limited upside vs smaller alternatives.\n"
        )

    # Fundamentals rubric — pre-computed hard caps injected as explicit rules
    # so LLM cannot assign inflated scores on loss-making or declining companies.
    eps           = fund.get("eps")
    rev_growth    = fund.get("revenue_growth_yoy")
    profit_margin = fund.get("profit_margin")
    fcf           = fund.get("free_cash_flow")
    debt_equity   = fund.get("debt_equity")

    rubric_lines = []
    if eps is not None and eps < 0:
        rubric_lines.append(f"• EPS is NEGATIVE (${eps:.2f}) → fundamentals MUST be ≤ 0.35")
    if profit_margin is not None and profit_margin < 0:
        rubric_lines.append(f"• Profit margin is NEGATIVE ({profit_margin:.1%}) → fundamentals MUST be ≤ 0.40")
    if rev_growth is not None and rev_growth < -0.10:
        cap = 0.35 if rev_growth < -0.20 else 0.50
        rubric_lines.append(
            f"• Revenue DECLINED {rev_growth:.1%} YoY → fundamentals MUST be ≤ {cap}"
        )
    if fcf is not None and fcf < 0 and (eps is None or eps < 0):
        rubric_lines.append("• Free cash flow is NEGATIVE with no positive EPS → fundamentals MUST be ≤ 0.30")
    if eps is None:
        rubric_lines.append("• EPS data unavailable — cannot confirm profitability → fundamentals MUST be ≤ 0.55")
    if debt_equity is not None and debt_equity > 200 and (eps is None or eps <= 0):
        rubric_lines.append(
            f"• Debt/equity = {debt_equity:.0f}% with no positive earnings → fundamentals MUST be ≤ 0.40"
        )

    fundamentals_rules = ""
    if rubric_lines:
        fundamentals_rules = (
            "\n⚠️ FUNDAMENTALS SCORING CONSTRAINTS (these are mandatory caps — do not exceed them):\n"
            + "\n".join(rubric_lines) + "\n"
        )

    # 60-day price trend summary from technicals
    tech = raw_inputs.get("technicals") or {}
    pct60 = tech.get("pct_change_60d")
    hist = tech.get("price_history_60d") or []
    price_ctx = ""
    if hist and pct60 is not None:
        first_open = hist[0].get("open", "?")
        last_close = hist[-1].get("close", "?")
        price_ctx = (
            f"\nPrice trend (60 trading days): {first_open} -> {last_close}"
            f" ({pct60:+.1f}%)\n"
        )

    return (
        f"You are a financial analyst scoring {symbol} for {strategy} CFD strategy."
        f"{strategy_note}{fundamentals_rules}{price_ctx}\n"
        f"Research data:\n{json.dumps(raw_inputs, indent=2, default=str)}\n\n"
        f"Composite = fundamentals*0.30 + news_sentiment*0.20 + sector_momentum*0.20"
        f" + technicals*0.20 + risk*0.10. BUY threshold is {threshold}.\n"
        "Return ONLY valid JSON:\n"
        '{"fundamentals": 0.0, "news_sentiment": 0.0, "sector_momentum": 0.0, '
        '"technicals": 0.0, "risk": 0.0, '
        '"decision": "BUY or PASS or HOLD or REDUCE", '
        '"rationale": "2-3 sentences citing specific data", '
        '"key_risks": ["risk1"], "key_catalysts": ["catalyst1"]}'
    )


def _parse_raw_response(text: str) -> tuple:
    """Last-resort: extract what we can from raw LLM text."""
    decision, score = "PASS", 0.0
    fund = news = sector = tech = risk = 0.5
    rationale = ""
    def _clamp(v: float) -> float:
        return max(0.0, min(1.0, v))

    try:
        m = re.search(r"\{.*\}", text, re.DOTALL)
        if m:
            d = json.loads(m.group(0))
            decision  = str(d.get("decision", "PASS")).upper()
            fund      = _clamp(float(d.get("fundamentals", 0.5)))
            news      = _clamp(float(d.get("news_sentiment", 0.5)))
            sector    = _clamp(float(d.get("sector_momentum", 0.5)))
            tech      = _clamp(float(d.get("technicals", 0.5)))
            risk      = _clamp(float(d.get("risk", 0.5)))
            rationale = str(d.get("rationale", ""))
            score     = fund*0.30 + news*0.20 + sector*0.20 + tech*0.20 + risk*0.10
            # "score" override only if sane; ignore negative/garbage values
            if "score" in d:
                raw_score = float(d["score"])
                if 0.0 <= raw_score <= 10.0:
                    score = raw_score if raw_score <= 1.0 else raw_score / 10.0
    except Exception:
        pass
    score = max(0.0, min(1.0, score))
    return decision, round(score, 3), fund, news, sector, tech, risk, rationale


async def _call_claude_p(prompt: str) -> dict:
    url = os.getenv("CLAUDE_P_URL", "http://localhost:8080")
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{url}/v1/chat/completions",
            json={"model": "claude-p", "messages": [{"role": "user", "content": prompt}]},
            timeout=1800.0,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"]
        return {"llm_provider": "claude-p", "response": content}


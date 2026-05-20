"""Score-and-decide pipeline with Gemma4 primary / DeepSeek fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import Awaitable, Callable

import httpx
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

load_dotenv()

logger = logging.getLogger(__name__)



# ---------------------------------------------------------------------------
# Pydantic v2 schema for LLM scoring output
# ---------------------------------------------------------------------------


class ScoreOutput(BaseModel):
    """Validated LLM scoring output. All sub-scores optional for Gemma4 compat."""

    model_config = {"extra": "ignore"}

    fundamentals: float = Field(default=0.5, ge=0.0, le=1.0)
    news_sentiment: float = Field(default=0.5, ge=0.0, le=1.0)
    sector_momentum: float = Field(default=0.5, ge=0.0, le=1.0)
    technicals: float = Field(default=0.5, ge=0.0, le=1.0)
    risk: float = Field(default=0.5, ge=0.0, le=1.0)
    decision: str = "PASS"
    rationale: str = ""
    key_risks: list[str] = Field(default_factory=list)
    key_catalysts: list[str] = Field(default_factory=list)

    @field_validator("key_risks", "key_catalysts", mode="before")
    @classmethod
    def _coerce_list(cls, v: object) -> list[str]:
        """Gemma4 often returns a comma-separated string instead of a JSON array."""
        if isinstance(v, list):
            return [str(i) for i in v]
        if isinstance(v, str):
            return [s.strip() for s in v.split(",") if s.strip()]
        return []

    def model_post_init(self, __context: object) -> None:
        pass  # scores are validated as 0-1 natively; no normalisation needed


class ScoreValidationError(Exception):
    """Raised when LLM output fails schema validation after one retry."""

    def __init__(self, first_response: str, second_response: str) -> None:
        self.first_response = first_response
        self.second_response = second_response
        super().__init__(
            "LLM output failed schema validation on both attempts"
        )


async def validate_llm_response(
    raw: str,
    *,
    retry_llm: Callable[[str], Awaitable[str]] | None = None,
) -> ScoreOutput:
    """Parse *raw* JSON into a ``ScoreOutput``, retrying once on failure.

    If the first parse raises ``ValidationError`` and *retry_llm* is provided,
    a second attempt is made by asking the LLM to fix its JSON.  If both
    attempts fail, ``ScoreValidationError`` is raised.
    """
    import re as _re
    # Extract JSON from text — handles prose wrapping AND ```json``` code fences
    # Use first-{ to last-} (greedy) to capture nested arrays/objects
    _stripped = _re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=_re.MULTILINE)
    _json_match = _re.search(r"\{.*\}", _stripped, _re.DOTALL)
    _candidate = _json_match.group(0) if _json_match else _stripped
    try:
        return ScoreOutput.model_validate_json(_candidate)
    except (ValidationError, ValueError):
        pass
    try:
        return ScoreOutput.model_validate_json(raw)
    except (ValidationError, ValueError):
        pass

    if retry_llm is None:
        raise ScoreValidationError(raw, "")

    fix_prompt = (
        "Your previous JSON was invalid. Return ONLY valid JSON matching "
        f"this schema:\n{ScoreOutput.model_json_schema()}\n\n"
        f"Original response:\n{raw}"
    )
    second_raw = await retry_llm(fix_prompt)

    try:
        return ScoreOutput.model_validate_json(second_raw)
    except (ValidationError, ValueError):
        raise ScoreValidationError(raw, second_raw)


OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e2b")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_API_URL = os.getenv("DEEPSEEK_API_URL", "https://api.deepseek.com/v1")
CLAUDE_BRIDGE_URL = os.getenv("CLAUDE_BRIDGE_URL", "http://localhost:3580")
LLM_TIMEOUT_SECONDS = int(os.getenv("LLM_TIMEOUT_SECONDS", "120"))


async def _call_gemma4(client: httpx.AsyncClient, prompt: str) -> str:
    """Call Ollama's generate endpoint. Reads OLLAMA_URL/MODEL at call time."""
    url   = os.getenv("OLLAMA_URL",   OLLAMA_URL)    # re-read: allows test overrides
    model = os.getenv("OLLAMA_MODEL", OLLAMA_MODEL)  # re-read: allows test overrides
    resp = await client.post(
        f"{url}/api/generate",
        json={"model": model, "prompt": prompt, "stream": False},
        timeout=None,
    )
    resp.raise_for_status()
    return resp.json()["response"]


async def _call_deepseek(client: httpx.AsyncClient, prompt: str) -> str:
    """Call DeepSeek via OpenAI-compatible chat/completions endpoint."""
    resp = await client.post(
        f"{DEEPSEEK_API_URL}/chat/completions",
        headers={"Authorization": f"Bearer {DEEPSEEK_API_KEY}"},
        json={
            "model": "deepseek-chat",
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


async def _call_claude_bridge(client: httpx.AsyncClient, prompt: str) -> str:
    """Call claude-p bridge via /v1/messages endpoint."""
    bridge_url = os.getenv("CLAUDE_BRIDGE_URL", "http://localhost:3580")
    resp = await client.post(
        f"{bridge_url}/v1/messages",
        json={"messages": [{"role": "user", "content": prompt}]},
        timeout=60.0,
    )
    resp.raise_for_status()
    return resp.json()["content"][0]["text"]


async def score_and_decide(
    prompt: str,
    *,
    strategy: str = "small-cap",
    db_session: AsyncSession | None = None,
    run_id: int | None = None,
) -> dict:
    """Score a research prompt with Gemma4, falling back to DeepSeek on timeout.

    Returns a dict with at least ``llm_provider`` and ``response`` keys.
    """
    timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
    deepseek_url = os.getenv("DEEPSEEK_API_URL", "https://api.deepseek.com/v1")
    deepseek_key = os.getenv("DEEPSEEK_API_KEY", "")

    async with httpx.AsyncClient() as client:
        # --- primary: Gemma4 via Ollama (all strategies) ---
        if strategy == "large-cap":
            # large-cap: claude-p bridge primary → DeepSeek fallback
            try:
                response_text = await asyncio.wait_for(
                    _call_claude_bridge(client, prompt),
                    timeout=timeout,
                )
                llm_provider = "claude-p"
            except (asyncio.TimeoutError, httpx.TimeoutException, httpx.ConnectError, Exception) as exc:
                logger.warning("claude-p bridge unavailable (%s), falling back to DeepSeek", exc)
                try:
                    resp = await client.post(
                        f"{deepseek_url}/chat/completions",
                        headers={"Authorization": f"Bearer {deepseek_key}"},
                        json={"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}]},
                        timeout=60.0,
                    )
                    resp.raise_for_status()
                    response_text = resp.json()["choices"][0]["message"]["content"]
                    llm_provider = "deepseek"
                except Exception as ds_exc:
                    raise RuntimeError(f"Both claude-p and DeepSeek failed. bridge: {exc}; DeepSeek: {ds_exc}") from ds_exc
        else:
            # small-cap (default): Ollama primary → DeepSeek fallback
            try:
                response_text = await asyncio.wait_for(
                    _call_gemma4(client, prompt),
                    timeout=timeout,
                )
                llm_provider = os.getenv("OLLAMA_MODEL", OLLAMA_MODEL).split(":")[0]
            except (asyncio.TimeoutError, Exception) as exc:
                is_timeout = isinstance(exc, asyncio.TimeoutError)
                if is_timeout:
                    logger.warning("Ollama timeout after %ds", timeout)
                else:
                    logger.warning("Ollama error: %s", exc)
                # Only fall back to DeepSeek if an API key is configured
                if not deepseek_key:
                    raise RuntimeError(f"Ollama failed and no DeepSeek key configured: {exc}") from exc
                try:
                    resp = await client.post(
                        f"{deepseek_url}/chat/completions",
                        headers={"Authorization": f"Bearer {deepseek_key}"},
                        json={"model": "deepseek-chat", "messages": [{"role": "user", "content": prompt}]},
                        timeout=60.0,
                    )
                    resp.raise_for_status()
                    response_text = resp.json()["choices"][0]["message"]["content"]
                    llm_provider = "deepseek"
                except Exception as ds_exc:
                    raise RuntimeError(f"Both Ollama and DeepSeek failed. Ollama: {exc}; DeepSeek: {ds_exc}") from ds_exc

        # --- validate LLM response against ScoreOutput schema ---
        async def _retry_llm(fix_prompt: str) -> str:
            """Re-call the same provider that produced the first response."""
            if llm_provider in ("gemma4", "qwen2.5", "llama3.2") or llm_provider.startswith(("gemma", "qwen", "llama", "mistral")):
                return await _call_gemma4(client, fix_prompt)
            if llm_provider == "claude-p":
                return await _call_claude_bridge(client, fix_prompt)
            resp = await client.post(
                f"{deepseek_url}/chat/completions",
                headers={"Authorization": f"Bearer {deepseek_key}"},
                json={
                    "model": "deepseek-chat",
                    "messages": [{"role": "user", "content": fix_prompt}],
                },
                timeout=60.0,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]

        try:
            validated = await validate_llm_response(
                response_text, retry_llm=_retry_llm
            )
            result = {
                "llm_provider": llm_provider,
                "response": response_text,
                "validated": validated,
            }
        except ScoreValidationError:
            logger.warning("LLM response failed schema validation after retry")
            result = {"llm_provider": llm_provider, "response": response_text}

    # --- persist llm_provider to DB ---
    if db_session is not None and run_id is not None:
        await _persist_provider(db_session, run_id, llm_provider)

    return result


async def score_and_decide_multipass(
    raw_inputs: dict,
    *,
    strategy: str = "small-cap",
) -> dict:
    """Three-pass scoring: focused technicals → focused fundamentals/news → synthesis.

    Passes 1 and 2 run in parallel. Pass 3 takes their structured output as input.
    Each pass is ~120 tokens — well within 3b model capability.
    Enabled by SCORING_MODE=multipass env var.
    """
    timeout = int(os.getenv("LLM_TIMEOUT_SECONDS", "120"))
    fund  = raw_inputs.get("fundamentals") or {}
    tech  = raw_inputs.get("technicals")   or {}
    news  = raw_inputs.get("news")         or []
    sect  = raw_inputs.get("sector")       or {}

    headlines = "; ".join(n.get("headline", "") for n in news[:3]) or "none"
    etf_ret = sect.get("etf_return_30d")
    sector_name = fund.get("sector", "unknown")

    pass1_prompt = (
        f"Analyze TECHNICALS only for CFD scoring (0.0-1.0 scale).\n"
        f"RSI={tech.get('rsi_14', 'null'):.1f}  " if tech.get('rsi_14') else "RSI=null  "
        f"pct_60d={tech.get('pct_change_60d', 'null')}%  "
        f"vs_50sma={tech.get('price_vs_50sma', 'null')}%  "
        f"vs_200sma={tech.get('price_vs_200sma', 'null')}%\n"
        "Rubric: RSI<30 → strong buy signal (+0.25), RSI>70 → overbought (-0.25), "
        "pct_60d>+15% → momentum (+0.10), vs_50sma>+5% → uptrend (+0.10).\n"
        'Output ONLY: {"technicals": float, "signal": "bearish/neutral/bullish", '
        '"rationale": "1 sentence citing RSI and trend numbers"}'
    )

    pe   = fund.get("pe_ratio")
    eps  = fund.get("eps")
    rev  = fund.get("revenue_growth_yoy")
    marg = fund.get("profit_margin")
    pass2_prompt = (
        f"Analyze FUNDAMENTALS and NEWS only for CFD scoring (0.0-1.0 scale).\n"
        f"EPS={eps}  PE={pe}  revenue_growth={rev}  profit_margin={marg}\n"
        f"News headlines: {headlines}\n"
        "Rubric: PE<15 +0.20, PE>100 -0.30; revenue>+20% +0.15; "
        "profit_margin>20% +0.10; 3+ positive headlines +0.20.\n"
        'Output ONLY: {"fundamentals": float, "news_sentiment": float, '
        '"rationale": "1 sentence citing EPS/PE and news"}'
    )

    async with httpx.AsyncClient() as client:
        r1_raw, r2_raw = await asyncio.gather(
            asyncio.wait_for(_call_gemma4(client, pass1_prompt), timeout=timeout),
            asyncio.wait_for(_call_gemma4(client, pass2_prompt), timeout=timeout),
        )

    def _extract(text: str) -> dict:
        import re as _re, json as _json
        stripped = _re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=_re.MULTILINE)
        m = _re.search(r"\{.*\}", stripped, _re.DOTALL)
        if m:
            try:
                return _json.loads(m.group(0))
            except Exception:
                pass
        return {}

    p1 = _extract(r1_raw)
    p2 = _extract(r2_raw)

    tech_score  = max(0.0, min(1.0, float(p1.get("technicals",  0.5))))
    fund_score  = max(0.0, min(1.0, float(p2.get("fundamentals", 0.5))))
    news_score  = max(0.0, min(1.0, float(p2.get("news_sentiment", 0.4))))
    tech_signal = p1.get("signal", "neutral")
    tech_rat    = p1.get("rationale", "")
    fund_rat    = p2.get("rationale", "")

    sector_score = 0.5
    if etf_ret is not None:
        sector_score = 0.5 + min(0.3, max(-0.3, float(etf_ret) * 3))

    threshold = 0.70 if strategy == "large-cap" else 0.65
    pass3_prompt = (
        f"Synthesize CFD research into final JSON score.\n"
        f"technicals={tech_score:.2f} ({tech_signal}: {tech_rat})\n"
        f"fundamentals={fund_score:.2f}  news_sentiment={news_score:.2f} ({fund_rat})\n"
        f"sector={sector_name}  sector_score={sector_score:.2f}  strategy={strategy}\n"
        f"Weights: fund×0.30 + news×0.20 + sector×0.20 + tech×0.20 + risk×0.10. BUY≥{threshold}.\n"
        "In rationale cite the specific scores and key reasons from above.\n"
        'Return ONLY JSON: {"fundamentals":0.0,"news_sentiment":0.0,'
        '"sector_momentum":0.0,"technicals":0.0,"risk":0.5,'
        '"decision":"BUY or PASS or HOLD","rationale":"2-3 sentences",'
        '"key_risks":["r1"],"key_catalysts":["c1"]}'
    )

    async with httpx.AsyncClient() as client:
        p3_raw = await asyncio.wait_for(
            _call_gemma4(client, pass3_prompt), timeout=timeout
        )

    try:
        validated = await validate_llm_response(p3_raw)
    except ScoreValidationError:
        logger.warning("multipass: synthesis failed schema validation — using aggregated scores")
        composite = fund_score*0.30 + news_score*0.20 + sector_score*0.20 + tech_score*0.20 + 0.5*0.10
        validated = ScoreOutput(
            fundamentals=fund_score,
            news_sentiment=news_score,
            sector_momentum=sector_score,
            technicals=tech_score,
            risk=0.5,
            decision="BUY" if composite >= threshold else "PASS",
            rationale=f"Tech: {tech_rat} Fund: {fund_rat}",
            key_risks=[],
            key_catalysts=[],
        )

    return {
        "llm_provider": os.getenv("OLLAMA_MODEL", OLLAMA_MODEL).split(":")[0] + "-multipass",
        "response": p3_raw,
        "validated": validated,
    }


async def _persist_provider(
    session: AsyncSession, run_id: int, llm_provider: str
) -> None:
    """Write llm_provider into the raw_inputs JSONB column."""
    stmt = text(
        "UPDATE cfd_research_runs "
        "SET raw_inputs = COALESCE(raw_inputs, '{}'::jsonb) || :patch "
        "WHERE id = :run_id"
    )
    await session.execute(
        stmt,
        {"patch": json.dumps({"llm_provider": llm_provider}), "run_id": run_id},
    )
    await session.commit()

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
    """Call Gemma4 via Ollama's generate endpoint."""
    resp = await client.post(
        f"{OLLAMA_URL}/api/generate",
        json={"model": OLLAMA_MODEL, "prompt": prompt, "stream": False},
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
                llm_provider = OLLAMA_MODEL.split(":")[0]  # e.g. "qwen2.5" or "gemma4"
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

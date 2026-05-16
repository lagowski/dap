"""Score-and-decide pipeline with Gemma4 primary / DeepSeek fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import os

import httpx
from dotenv import load_dotenv
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

load_dotenv()

logger = logging.getLogger(__name__)

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "gemma4:e2b")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DEEPSEEK_API_URL = os.getenv("DEEPSEEK_API_URL", "https://api.deepseek.com/v1")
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


async def score_and_decide(
    prompt: str,
    *,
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
        # --- primary: Gemma4 via Ollama ---
        try:
            response_text = await asyncio.wait_for(
                _call_gemma4(client, prompt),
                timeout=timeout,
            )
            llm_provider = "gemma4"
        except (asyncio.TimeoutError, Exception) as exc:
            is_timeout = isinstance(exc, asyncio.TimeoutError)
            if is_timeout:
                logger.warning(
                    "Gemma4 timeout after %ds, falling back to DeepSeek", timeout
                )
            else:
                logger.warning(
                    "Gemma4 error (%s), falling back to DeepSeek", exc
                )

            # --- fallback: DeepSeek ---
            try:
                # Re-read env so tests can monkeypatch between calls
                resp = await client.post(
                    f"{deepseek_url}/chat/completions",
                    headers={"Authorization": f"Bearer {deepseek_key}"},
                    json={
                        "model": "deepseek-chat",
                        "messages": [{"role": "user", "content": prompt}],
                    },
                    timeout=60.0,
                )
                resp.raise_for_status()
                response_text = resp.json()["choices"][0]["message"]["content"]
                llm_provider = "deepseek"
            except Exception as ds_exc:
                raise RuntimeError(
                    f"Both Gemma4 and DeepSeek failed. "
                    f"Gemma4: {exc}; DeepSeek: {ds_exc}"
                ) from ds_exc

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

"""Telegram sweep summary formatting and sending."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


def _score_emoji(score: float) -> str:
    if score >= 0.7:
        return "\U0001f7e2"  # green circle
    if score >= 0.5:
        return "\U0001f7e1"  # yellow circle
    return "\U0001f534"  # red circle


def format_sweep_summary(
    ranked: list[dict[str, Any]],
    watchlist: str,
    total_symbols: int,
    failed_count: int,
    runtime_seconds: float,
) -> str:
    """Build the ranked Telegram summary message."""
    mins, secs = divmod(int(runtime_seconds), 60)

    lines: list[str] = [
        f"\U0001f3c1 Sweep: {watchlist} \u2014 {total_symbols} symbols"
        f" ({failed_count} failed)",
        "\u2500" * 30,
    ]

    for i, result in enumerate(ranked[:10], 1):
        emoji = _score_emoji(result["score"])
        sector = result.get("sector", "")
        sector_tag = f" ({sector})" if sector else ""
        lines.append(
            f"{emoji} {i}. {result['symbol']}  {result['score']:.2f}"
            f" {result['decision']}{sector_tag}"
        )

    lines.append(f"\u23f1 Runtime: {mins}m {secs:02d}s")
    return "\n".join(lines)


async def send_message(text: str) -> None:
    """POST a message to the Telegram Bot API."""
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

    if not token or not chat_id:
        logger.warning("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping send")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json={"chat_id": chat_id, "text": text}, timeout=30.0)
        resp.raise_for_status()
        logger.info("Telegram message sent (chat_id=%s)", chat_id)

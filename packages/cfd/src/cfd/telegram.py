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

    top = ranked[:10]

    lines: list[str] = [
        f"🏁 Sweep: {watchlist} — {len(top)} of {total_symbols} symbols"
        f" ({failed_count} failed)",
    ]

    for i, result in enumerate(top, 1):
        emoji = _score_emoji(result["score"])
        # Price from raw_inputs.fundamentals.price or top-level price field
        raw = result.get("raw_inputs", {}) or {}
        fund = raw.get("fundamentals") or {}
        price = fund.get("price") if isinstance(fund, dict) else None
        price_tag = f" ${price:.2f}" if price else ""
        lines.append(
            f"{emoji} {i}. {result['symbol']}{price_tag}  {result['score']:.2f} {result['decision']}"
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


def _ascii_bar(score: float, width: int = 10) -> str:
    """Return an ASCII bar chart like '████████░░' for a 0.0–1.0 score."""
    filled = round(score * width)
    return "\u2588" * filled + "\u2591" * (width - filled)



def _dim_score(value: object) -> float:
    """Extract 0-1 score from either a float or a legacy dict with a 'score' key."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, dict):
        return float(value.get("score", 0.0))
    return 0.0

def format_human_gate_message(
    run_id: str,
    symbol: str,
    score_data: dict,
) -> str:
    """Format the Telegram human-gate approval message with ASCII bar charts.

    *score_data* must contain top-level ``decision``, ``score``, ``confidence``,
    and per-dimension dicts (``fundamentals``, ``technicals``, ``news``,
    ``sector``, ``risk``) each carrying a ``score`` float.
    """
    decision = score_data.get("decision", "PASS")
    overall = score_data.get("score", 0.0)
    confidence = score_data.get("confidence", "MEDIUM")
    emoji = _score_emoji(overall)

    dims = [
        ("Fundamentals", _dim_score(score_data.get("fundamentals"))),
        ("News sentiment", _dim_score(score_data.get("news_sentiment"))),
        ("Sector", _dim_score(score_data.get("sector_momentum"))),
        ("Technicals", _dim_score(score_data.get("technicals"))),
        ("Risk (inv)", _dim_score(score_data.get("risk"))),
    ]


    sep = "\u2500" * 32

    lines: list[str] = [
        f"\U0001f50d {symbol} \u2014 {emoji} {decision} ({overall:.2f}) {confidence}",
        sep,
    ]

    for label, val in dims:
        bar = _ascii_bar(val)
        lines.append(f"\U0001f4ca {label + ':':16s} {val:.2f}  {bar}")

    lines.append(sep)

    rationale = score_data.get("rationale", "")
    if rationale:
        lines.append(f"\U0001f4dd {rationale}")
        lines.append(sep)

    short_id = run_id[:6]
    lines.append(f"\u2705 /approve_{short_id}  \u274c /reject_{short_id}")

    return "\n".join(lines)


async def notify_human_gate(run_id: str, symbol: str, score_data: dict) -> None:
    """Send the human-gate approval message to Telegram.

    If ``TELEGRAM_BOT_TOKEN`` or ``TELEGRAM_CHAT_ID`` are not set the call is
    silently skipped with a warning log.
    """
    token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "")

    if not token or not chat_id:
        logger.warning("TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set; skipping gate notification")
        return

    text = format_human_gate_message(run_id, symbol, score_data)
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json={"chat_id": chat_id, "text": text}, timeout=30.0)
        resp.raise_for_status()
        logger.info("Human gate message sent for %s (run_id=%s)", symbol, run_id)


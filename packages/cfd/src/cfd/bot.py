"""Telegram bot polling loop — handles /approve_* and /reject_* commands."""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
POLL_TIMEOUT = 30  # long-poll timeout in seconds

_APPROVE_RE = re.compile(r"^/approve_([a-f0-9]+)$")
_REJECT_RE = re.compile(r"^/reject_([a-f0-9]+)$")


async def process_approval(
    run_id_prefix: str,
    approved: bool,
    approved_by: str,
    *,
    _get_conn: Any = None,
) -> str:
    """Update cfd_research_runs approval columns for the matching run.

    Returns a user-facing reply string.
    """
    if _get_conn is None:
        import psycopg

        conn = psycopg.connect(os.getenv("DATABASE_URL", ""))
    else:
        conn = _get_conn()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE cfd_research_runs "
                "SET approved = %s, approved_at = %s, approved_by = %s "
                "WHERE dap_run_id LIKE %s",
                (
                    approved,
                    datetime.now(timezone.utc) if approved else None,
                    approved_by,
                    f"{run_id_prefix}%",
                ),
            )
            if cur.rowcount == 0:
                return f"\u274c Run not found: {run_id_prefix}"
            conn.commit()
            action = "Approved" if approved else "Rejected"
            return f"\u2705 {action} by {approved_by}"
    finally:
        conn.close()


async def _reply(chat_id: str, text: str, token: str) -> None:
    """Send a reply message to Telegram."""
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json={"chat_id": chat_id, "text": text}, timeout=10.0)
        resp.raise_for_status()


async def _handle_update(update: dict, token: str, *, _get_conn: Any = None) -> None:
    """Process a single Telegram update."""
    message = update.get("message", {})
    text = message.get("text", "").strip()
    chat_id = str(message.get("chat", {}).get("id", ""))
    from_user = message.get("from", {}).get("username", "unknown")

    if not text or not chat_id:
        return

    approve_match = _APPROVE_RE.match(text)
    reject_match = _REJECT_RE.match(text)

    if approve_match:
        reply = await process_approval(
            approve_match.group(1), approved=True, approved_by=from_user, _get_conn=_get_conn
        )
        await _reply(chat_id, reply, token)
    elif reject_match:
        reply = await process_approval(
            reject_match.group(1), approved=False, approved_by=from_user, _get_conn=_get_conn
        )
        await _reply(chat_id, reply, token)


async def poll_loop(*, _get_conn: Any = None) -> None:
    """Long-poll the Telegram Bot API for updates and dispatch commands."""
    token = BOT_TOKEN
    if not token:
        logger.error("TELEGRAM_BOT_TOKEN not set — cannot start bot")
        return

    offset = 0
    url = f"https://api.telegram.org/bot{token}/getUpdates"

    logger.info("Bot polling started")
    async with httpx.AsyncClient() as client:
        while True:
            try:
                resp = await client.get(
                    url,
                    params={"offset": offset, "timeout": POLL_TIMEOUT},
                    timeout=POLL_TIMEOUT + 5,
                )
                resp.raise_for_status()
                data = resp.json()

                for update in data.get("result", []):
                    await _handle_update(update, token, _get_conn=_get_conn)
                    offset = update["update_id"] + 1
            except Exception as exc:
                logger.warning("Poll error: %s", exc)
                await asyncio.sleep(5)


def main() -> int:
    """Entry point: ``python -m cfd.bot``."""
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(poll_loop())
    except KeyboardInterrupt:
        logger.info("Bot stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

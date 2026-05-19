"""deadman_alert.py — fires at 07:15 UTC if Claude second-pass silently skipped.

Checks two failure modes:
  1. Sweep ran and produced BUY rows, but claude_decision is still NULL — Claude pass failed.
  2. No sweep rows at all for today — the Gemma4 sweep itself may have not run.

Only runs Mon–Fri (enforced by CronJob schedule).
"""
from __future__ import annotations

import logging
import os
from datetime import date

import httpx
import psycopg
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL     = os.getenv("DATABASE_URL", "")
TELEGRAM_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")


def send_telegram(text: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("Telegram not configured — would have sent: %s", text)
        return
    try:
        with httpx.Client(timeout=15.0) as client:
            client.post(
                f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                json={"chat_id": TELEGRAM_CHAT_ID, "text": text},
            )
    except Exception as exc:
        logger.error("Telegram send failed: %s", exc)


def check(conn: psycopg.Connection) -> None:
    today = date.today()
    with conn.cursor() as cur:
        # Total sweep rows for today
        cur.execute(
            "SELECT COUNT(*) FROM cfd_research_runs WHERE run_date = %s",
            (today,),
        )
        total_today: int = cur.fetchone()[0]

        if total_today == 0:
            msg = (
                f"⚠️ CFD sweep alert — {today}\n"
                "No research rows found for today. The Gemma4 sweep may not have run.\n"
                "Check: kubectl logs -n trading -l job=daily-watchlist --tail=50"
            )
            logger.warning(msg)
            send_telegram(msg)
            return

        # BUYs that Gemma4 found but Claude never reviewed
        cur.execute(
            """SELECT COUNT(*) FROM cfd_research_runs
               WHERE run_date = %s
                 AND decision = 'BUY'
                 AND claude_decision IS NULL""",
            (today,),
        )
        unreviewed: int = cur.fetchone()[0]

    if unreviewed > 0:
        msg = (
            f"⚠️ CFD second-pass alert — {today}\n"
            f"Claude reviewed 0 of {unreviewed} BUY signal(s) — claude_decision is NULL.\n"
            "Likely cause: dixter-pc down or Claude Bridge (:3580) unreachable.\n"
            "Check: ssh -p 2222 dixter@10.204.201.9 'systemctl status cfd-claude-analysis'"
        )
        logger.warning(msg)
        send_telegram(msg)
    else:
        logger.info("Dead-man check passed — %d sweep rows, no unreviewed BUYs", total_today)


if __name__ == "__main__":
    with psycopg.connect(DATABASE_URL) as conn:
        check(conn)

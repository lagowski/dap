"""deadman_alert.py — two dead-man checks for the CFD pipeline.

Morning check (07:15 UTC, --morning or default):
  1. Sweep ran but claude_decision is NULL on top-scored rows — Claude pass failed.
  2. No cfd_research_runs rows at all today — sweep didn't run.

EOD check (23:59 UTC, --eod):
  3. No cfd_sweep row in training_jobs reached status='completed' today —
     Phase 2 dispatch either never fired or every slice failed.

Only runs Mon–Fri (enforced by CronJob schedules).
"""
from __future__ import annotations

import logging
import os
import sys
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
_TELEGRAM_ENABLED = False  # set to True only when --telegram flag is passed


def send_telegram(text: str) -> None:
    if not _TELEGRAM_ENABLED:
        logger.info("Dry run — pass --telegram to send alerts. Would have sent: %s", text[:80])
        return
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        logger.warning("Telegram not configured")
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

        # Top-scored rows that Claude never reviewed (CLAUDE_REVIEW_MODE=top_n)
        top_n = int(os.getenv("CLAUDE_REVIEW_TOP_N", "20"))
        cur.execute(
            """SELECT COUNT(*) FROM (
                 SELECT id FROM cfd_research_runs
                 WHERE run_date = %s
                   AND claude_decision IS NULL
                 ORDER BY score DESC
                 LIMIT %s
               ) t""",
            (today, top_n),
        )
        unreviewed: int = cur.fetchone()[0]

    if unreviewed > 0:
        msg = (
            f"⚠️ CFD second-pass alert — {today}\n"
            f"Top {top_n} symbols have no claude_decision — Claude pass didn't run.\n"
            "Likely cause: dixter-pc down or cfd-claude-analysis.service failed.\n"
            "Check: ssh -p 2222 dixter@10.204.201.9 'systemctl status cfd-claude-analysis'"
        )
        logger.warning(msg)
        send_telegram(msg)
    else:
        logger.info("Dead-man check passed — %d sweep rows, no unreviewed BUYs", total_today)


def check_eod(conn: psycopg.Connection) -> None:
    """EOD check (23:59 UTC): verify at least one cfd_sweep job completed today."""
    today = date.today()
    with conn.cursor() as cur:
        cur.execute(
            """SELECT COUNT(*) FROM training_jobs
               WHERE workload_type = 'cfd_sweep'
                 AND created_at::date = %s
                 AND status = 'completed'""",
            (today,),
        )
        completed: int = cur.fetchone()[0]

    if completed == 0:
        # Also check if any were even attempted today
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*), string_agg(status, ', ') FROM training_jobs "
                "WHERE workload_type = 'cfd_sweep' AND created_at::date = %s",
                (today,),
            )
            total, statuses = cur.fetchone()

        if total == 0:
            detail = "No cfd_sweep jobs were inserted today — CronJob may not have fired."
        else:
            detail = f"{total} job(s) inserted but none completed. Statuses: {statuses}."

        msg = (
            f"⚠️ CFD sweep EOD alert — {today}\n"
            f"{detail}\n"
            "Check: kubectl logs -n trading -l job=daily-watchlist --tail=50\n"
            "       kubectl get pods -n trading | grep cfd"
        )
        logger.warning(msg)
        send_telegram(msg)
    else:
        logger.info("EOD check passed — %d cfd_sweep job(s) completed today", completed)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--eod", action="store_true")
    parser.add_argument("--telegram", action="store_true",
                        help="Send Telegram alerts (omit for dry-run / manual use)")
    args = parser.parse_args()

    if args.telegram:
        _TELEGRAM_ENABLED = True  # noqa: PLW0603

    with psycopg.connect(DATABASE_URL) as conn:
        if args.eod:
            check_eod(conn)
        else:
            check(conn)

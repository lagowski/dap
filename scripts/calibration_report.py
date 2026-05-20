"""Calibration report — win rate and avg return by sector/strategy."""

from __future__ import annotations

import logging
import os
from collections import defaultdict
from typing import Any

import httpx

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

CALIBRATION_SQL = """\
SELECT r.symbol, r.strategy, u.sector, o.return_60d
  FROM cfd_research_runs r
  JOIN cfd_outcomes o ON o.research_run_id = r.id
  LEFT JOIN cfd_universe u ON u.symbol = r.symbol
 WHERE r.decision = 'BUY'
   AND o.return_60d IS NOT NULL
"""

TELEGRAM_TOKEN   = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")


def _get_connection():  # pragma: no cover
    import psycopg  # noqa: PLC0415
    from dotenv import load_dotenv  # noqa: PLC0415

    load_dotenv()
    return psycopg.connect(os.environ["DATABASE_URL"])


def generate_report(conn: Any) -> dict[str, Any]:
    """Query BUY calls with filled 60d outcomes and compute stats."""
    cur = conn.cursor()
    cur.execute(CALIBRATION_SQL)
    rows = cur.fetchall()

    total = len(rows)
    if total == 0:
        return {
            "total": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "avg_return_60d": 0.0,
            "sector_breakdown": {},
            "strategy_breakdown": {},
        }

    wins = sum(1 for r in rows if r[3] > 0)
    losses = total - wins
    # return_60d is stored as a decimal (0.12 = +12%) — multiply by 100 for display
    avg_return = round(sum(r[3] for r in rows) / total * 100, 1)

    sector_sums: dict[str, list[float]] = defaultdict(list)
    strategy_sums: dict[str, list[float]] = defaultdict(list)

    for _symbol, strategy, sector, return_60d in rows:
        sector_key = sector if sector is not None else "Unknown"
        sector_sums[sector_key].append(return_60d * 100)
        if strategy is not None:
            strategy_sums[strategy].append(return_60d * 100)

    sector_breakdown = {
        k: round(sum(v) / len(v), 1) for k, v in sorted(sector_sums.items())
    }
    strategy_breakdown = {
        k: round(sum(v) / len(v), 1) for k, v in sorted(strategy_sums.items())
    }

    return {
        "total": total,
        "wins": wins,
        "losses": losses,
        "win_rate": round(wins / total * 100, 1),
        "avg_return_60d": avg_return,
        "sector_breakdown": sector_breakdown,
        "strategy_breakdown": strategy_breakdown,
    }


def format_report(data: dict[str, Any]) -> str:
    """Format report data as markdown."""
    lines: list[str] = []
    lines.append("# Calibration Report\n")

    total = data["total"]
    wins = data["wins"]
    losses = data["losses"]
    avg = data["avg_return_60d"]
    sign = "+" if avg >= 0 else ""

    lines.append(
        f"Of my last {total} BUY calls, {wins} are up, {losses} are down. "
        f"Average return at 60 days: {sign}{avg}%.\n"
    )

    lines.append(f"- **Total BUY calls:** {total}")
    lines.append(f"- **Win rate:** {data['win_rate']}%")
    lines.append(f"- **Avg 60d return:** {sign}{avg}%\n")

    if data["sector_breakdown"]:
        lines.append("## Sector Breakdown\n")
        lines.append("| Sector | Avg 60d Return |")
        lines.append("| --- | --- |")
        for sector, ret in data["sector_breakdown"].items():
            s = "+" if ret >= 0 else ""
            lines.append(f"| {sector} | {s}{ret}% |")
        lines.append("")

    if data["strategy_breakdown"]:
        lines.append("## Strategy Breakdown\n")
        lines.append("| Strategy | Avg 60d Return |")
        lines.append("| --- | --- |")
        for strategy, ret in data["strategy_breakdown"].items():
            s = "+" if ret >= 0 else ""
            lines.append(f"| {strategy} | {s}{ret}% |")
        lines.append("")

    return "\n".join(lines)


def format_telegram(data: dict[str, Any]) -> str | None:
    """Return a Telegram-ready summary, or None if there's no data yet."""
    total = data["total"]
    if total == 0:
        return None

    avg = data["avg_return_60d"]
    sign = "+" if avg >= 0 else ""
    lines = [
        f"📊 CFD Calibration Report",
        f"BUY calls with 60d outcomes: {total}",
        f"Win rate: {data['win_rate']}%  ({data['wins']}↑ / {data['losses']}↓)",
        f"Avg 60d return: {sign}{avg}%",
    ]

    if data["sector_breakdown"]:
        best = max(data["sector_breakdown"].items(), key=lambda x: x[1])
        worst = min(data["sector_breakdown"].items(), key=lambda x: x[1])
        best_s = "+" if best[1] >= 0 else ""
        worst_s = "+" if worst[1] >= 0 else ""
        lines.append(f"Best sector:  {best[0]} ({best_s}{best[1]}%)")
        lines.append(f"Worst sector: {worst[0]} ({worst_s}{worst[1]}%)")

    if data["strategy_breakdown"]:
        lines.append("")
        for strat, ret in data["strategy_breakdown"].items():
            s = "+" if ret >= 0 else ""
            lines.append(f"{strat}: {s}{ret}%")

    return "\n".join(lines)


def send_telegram(text: str) -> None:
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


def main() -> None:
    """CLI entry point — print report to stdout, optionally send Telegram.

    Pass --telegram to send the Telegram summary. Without it the report is
    printed to stdout only — safe for manual/debug runs.
    """
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--telegram", action="store_true",
                        help="Send Telegram summary (omit for dry-run / manual use)")
    args = parser.parse_args()

    conn = _get_connection()
    data = generate_report(conn)
    report = format_report(data)
    print(report)

    tg = format_telegram(data)
    if not args.telegram:
        logger.info("Dry run — pass --telegram to send to Telegram")
        return
    if tg:
        send_telegram(tg)
    else:
        logger.info("No calibration data yet — Telegram skipped")


if __name__ == "__main__":
    main()

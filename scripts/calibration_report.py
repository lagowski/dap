"""Calibration report — win rate and avg return by sector/strategy."""

from __future__ import annotations

import os
from collections import defaultdict
from typing import Any

CALIBRATION_SQL = """\
SELECT r.symbol, r.strategy, r.sector, o.return_60d
  FROM cfd_research_runs r
  JOIN cfd_outcomes o ON o.research_run_id = r.id
 WHERE r.decision = 'BUY'
   AND o.return_60d IS NOT NULL
"""


def _get_connection():  # pragma: no cover
    """Return a psycopg connection using env vars."""
    import psycopg  # noqa: PLC0415
    from dotenv import load_dotenv  # noqa: PLC0415

    load_dotenv()
    return psycopg.connect(
        host=os.environ["DB_HOST"],
        port=int(os.environ.get("DB_PORT", "5432")),
        dbname=os.environ["DB_NAME"],
        user=os.environ["DB_USER"],
        password=os.environ["DB_PASSWORD"],
    )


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
    avg_return = round(sum(r[3] for r in rows) / total, 1)

    sector_sums: dict[str, list[float]] = defaultdict(list)
    strategy_sums: dict[str, list[float]] = defaultdict(list)

    for _symbol, strategy, sector, return_60d in rows:
        sector_key = sector if sector is not None else "Unknown"
        sector_sums[sector_key].append(return_60d)
        if strategy is not None:
            strategy_sums[strategy].append(return_60d)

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


def main() -> None:
    """CLI entry point — print calibration report to stdout."""
    conn = _get_connection()
    data = generate_report(conn)
    print(format_report(data))


if __name__ == "__main__":
    main()

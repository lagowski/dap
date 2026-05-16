"""Track record module — last 50 BUY calls with 30/60/90d outcomes."""

from __future__ import annotations

from typing import Any

TRACK_RECORD_SQL = """\
SELECT r.symbol,
       r.run_date,
       r.score,
       o.return_30d,
       o.return_60d,
       o.return_90d
  FROM cfd_research_runs r
  JOIN cfd_outcomes o ON o.run_id = r.id
 WHERE r.decision = 'BUY'
 ORDER BY r.run_date DESC
 LIMIT 50
"""


def get_track_record(conn: Any) -> list[dict[str, Any]]:
    """Return the last 50 BUY calls with outcome data and win/loss flag."""
    cur = conn.cursor()
    cur.execute(TRACK_RECORD_SQL)
    columns = ["symbol", "run_date", "score", "return_30d", "return_60d", "return_90d"]
    rows = []
    for row in cur.fetchall():
        rec = dict(zip(columns, row))
        rec["is_win"] = rec["return_60d"] is not None and rec["return_60d"] > 0
        rows.append(rec)
    return rows


def compute_summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute aggregate stats from track record rows."""
    total = len(rows)
    if total == 0:
        return {"total": 0, "win_rate": 0.0, "avg_return_60d": 0.0}

    wins = sum(1 for r in rows if r.get("is_win"))
    win_rate = round(wins / total * 100, 1)
    avg_return_60d = round(
        sum(r.get("return_60d", 0) or 0 for r in rows) / total, 1
    )
    return {"total": total, "win_rate": win_rate, "avg_return_60d": avg_return_60d}

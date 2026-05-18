"""cfd_sweep_phase2.py — Phase 2 entry point: INSERT jobs into training_jobs.

Replaces the direct `python -m cfd.sweep` CronJob.
Instead of running the sweep itself, inserts a cfd_sweep row into training_jobs
so the Orchestrator dispatches it to an available Contabo (qwen2.5:7b).

Requires: training_jobs.workload_type column (Phase 2 schema migration).
Falls back to direct sweep if column not yet added (graceful degradation).
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone

import psycopg
from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
logger = logging.getLogger(__name__)

DATABASE_URL = os.getenv("DATABASE_URL", "")
WATCHLIST    = os.getenv("TARGET_WATCHLIST", "daily")


def workload_type_exists(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='training_jobs' AND column_name='workload_type'"
        )
        return cur.fetchone() is not None


def insert_cfd_job(conn: psycopg.Connection, watchlist: str) -> int:
    """Insert one cfd_sweep job into training_jobs. Returns the new job id."""
    job_id_str = f"cfd_sweep_{datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')}"
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO training_jobs
               (symbol, direction, signal_name, timeframe,
                workload_type, status, queue_type)
               VALUES (%s, %s, %s, %s, %s, %s, %s)
               RETURNING id""",
            (
                watchlist,      # symbol  — watchlist name
                "long",         # direction — convention
                "cfd_sweep",    # signal_name
                "D1",           # timeframe
                "cfd_sweep",    # workload_type (new column)
                "pending",
                "cfd",
            ),
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else -1


def fallback_direct_sweep(watchlist: str) -> None:
    """Run sweep directly if Phase 2 schema not yet deployed."""
    import subprocess, sys
    logger.warning("workload_type column not found — falling back to direct sweep")
    result = subprocess.run(
        [sys.executable, "-m", "cfd.sweep", "--watchlist", watchlist],
        check=False,
    )
    sys.exit(result.returncode)


def main() -> None:
    watchlist = sys.argv[1] if len(sys.argv) > 1 else WATCHLIST

    with psycopg.connect(DATABASE_URL) as conn:
        if not workload_type_exists(conn):
            fallback_direct_sweep(watchlist)
            return  # unreachable — fallback exits

        job_id = insert_cfd_job(conn, watchlist)

    logger.info(
        "Inserted cfd_sweep job id=%d for watchlist='%s' — "
        "Orchestrator will dispatch to available Contabo",
        job_id, watchlist,
    )


if __name__ == "__main__":
    main()

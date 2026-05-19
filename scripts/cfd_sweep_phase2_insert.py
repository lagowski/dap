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

DATABASE_URL     = os.getenv("DATABASE_URL", "")
WATCHLIST        = os.getenv("TARGET_WATCHLIST", "daily")
CONTABO_MACHINES = [
    m.strip()
    for m in os.getenv("CFD_CONTABO_MACHINES", "contabo-01,contabo-02,contabo-04").split(",")
    if m.strip()
]
# When >= 3 Contabo machines are available, split the watchlist into 3 slices
# so each machine handles ~30 symbols in parallel.
CONTABO_COUNT = int(os.getenv("CONTABO_COUNT", "1"))


def workload_type_exists(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_name='training_jobs' AND column_name='workload_type'"
        )
        return cur.fetchone() is not None


CONTABO_MODEL = "qwen2.5:7b"  # Contabos only ever run qwen — never reads OLLAMA_MODEL env var


def _short_symbol(watchlist: str) -> str:
    """Return a ≤10-char symbol for the training_jobs.symbol column (VARCHAR 10).

    metadata['watchlist'] carries the full name (e.g. 'daily_0_30') for the
    Orchestrator → run_cfd_sweep.sh.  The symbol column just needs a unique,
    human-readable row identifier — abbreviate the base watchlist name to 'dly'.
      daily_0_30  → dly_0_30   (8 chars)
      daily_30_60 → dly_30_60  (9 chars)
      daily_60_90 → dly_60_90  (9 chars)
      daily       → daily      (5 chars, unsliced)
    """
    return watchlist.replace("daily", "dly", 1)[:10]


def insert_cfd_job(
    conn: psycopg.Connection,
    watchlist: str,
    slice_start: int | None = None,
    slice_end: int | None = None,
) -> int:
    """Insert one cfd_sweep job into training_jobs. Returns the new job id.

    ``watchlist`` is the full slice name (e.g. 'daily_0_30') stored in metadata
    so the Orchestrator passes it verbatim to run_cfd_sweep.sh, which parses the
    _N_M suffix to extract --slice-start/--slice-end.

    ``symbol`` (VARCHAR 10) stores an abbreviated form — see _short_symbol().
    """
    metadata_dict: dict = {
        "launch_script": "~/cfd/scripts/run_cfd_sweep.sh",
        "watchlist":     watchlist,
        "model":         CONTABO_MODEL,
    }
    if slice_start is not None:
        metadata_dict["slice_start"] = slice_start
        metadata_dict["slice_end"]   = slice_end
    metadata = json.dumps(metadata_dict)
    with conn.cursor() as cur:
        cur.execute(
            """INSERT INTO training_jobs
               (symbol, direction, signal_name, timeframe,
                workload_type, status, queue_type, metadata)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id""",
            (
                _short_symbol(watchlist),   # ≤10 chars for VARCHAR(10)
                "long",
                "cfd_sweep",
                "D1",
                "cfd_sweep",
                "pending",
                "cfd",
                metadata,
            ),
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else -1


def _sliced_watchlist_names(base_watchlist: str) -> list[tuple[str, int, int]]:
    """Return three (slice_name, start, end) tuples for parallel Contabo dispatch.

    Slices are named ``<watchlist>_0_30`` etc.  run_cfd_sweep.sh parses the
    ``_N_M`` suffix; the explicit start/end are also written into metadata so
    the Orchestrator can pass them without re-parsing the name.
    """
    return [
        (f"{base_watchlist}_0_30",   0,  30),
        (f"{base_watchlist}_30_60", 30,  60),
        (f"{base_watchlist}_60_90", 60,  90),
    ]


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

        if CONTABO_COUNT >= 3:
            # Insert 3 sliced jobs so each Contabo handles ~30 symbols in parallel
            job_ids = []
            for name, start, end in _sliced_watchlist_names(watchlist):
                job_id = insert_cfd_job(conn, name, slice_start=start, slice_end=end)
                job_ids.append(job_id)
            logger.info(
                "Inserted %d sliced cfd_sweep jobs (ids=%s) for watchlist='%s' "
                "— CONTABO_COUNT=%d; Orchestrator will dispatch in parallel",
                len(job_ids), job_ids, watchlist, CONTABO_COUNT,
            )
        else:
            job_id = insert_cfd_job(conn, watchlist)
            logger.info(
                "Inserted cfd_sweep job id=%d for watchlist='%s' — "
                "Orchestrator will dispatch to available Contabo",
                job_id, watchlist,
            )


if __name__ == "__main__":
    main()

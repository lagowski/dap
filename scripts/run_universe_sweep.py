"""run_universe_sweep.py — Parallel full-universe sweep across DIXTER + dixter-pc.

Splits 1,528 symbols optimally by GPU speed:
  DIXTER    (RTX 2070S, 3.2s/sym):  slice 0    → 1200  (~13 min)
  dixter-pc (GTX 1660Ti, 13.2s/sym): slice 1200 → 1528  (~14 min)

Reports metrics snapshot after every BATCH_SIZE symbols land in the DB.

Usage:
  python scripts/run_universe_sweep.py
  python scripts/run_universe_sweep.py --batch-size 100 --dry-run
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime

import psycopg
from dotenv import load_dotenv

load_dotenv()

DATABASE_URL  = os.getenv("DATABASE_URL", "")
DIXTER_SLICE  = (0,    1200)
DIXTERPC_SLICE = (1200, 1528)
BATCH_SIZE    = 100
WATCHLIST     = "all-cfd"

# dixter-pc SSH config
DXPC_SSH  = ["ssh", "-p", "2222", "-o", "StrictHostKeyChecking=no", "dixter@192.168.1.100"]
DXPC_DB   = "postgresql://ai_model:q%23cCjmI5Tu3B@10.0.0.5:30432/ai_model"
_FINNHUB  = os.getenv("FINNHUB_API_KEY", "d5pkdipr01ql1b7fv1b0d5pkdipr01ql1b7fv1bg")
DXPC_ENV  = (
    "source ~/trading/.env; "
    "export DATABASE_URL=" + DXPC_DB + "; "
    "export OLLAMA_URL=http://localhost:11434; "
    "export OLLAMA_MODEL=qwen2.5:7b; "
    "export PROMPT_FORMAT=toon; "
    "export FINNHUB_API_KEY=" + _FINNHUB + "; "
    "export LLM_TIMEOUT_SECONDS=600; "
)


def metrics(conn: psycopg.Connection, run_date: str) -> dict:
    with conn.cursor() as cur:
        cur.execute("""
            SELECT
              COUNT(*)                                             AS total,
              SUM(CASE WHEN decision='BUY'  THEN 1 ELSE 0 END)   AS buys,
              SUM(CASE WHEN decision='HOLD' THEN 1 ELSE 0 END)   AS holds,
              SUM(CASE WHEN decision='PASS' THEN 1 ELSE 0 END)   AS passes,
              round(avg(score)::numeric, 3)                       AS avg_score,
              round(max(score)::numeric, 3)                       AS max_score,
              COUNT(DISTINCT symbol)                              AS unique_syms,
              string_agg(DISTINCT llm_provider, ', ')            AS providers
            FROM cfd_research_runs
            WHERE run_date = %s
        """, (run_date,))
        row = cur.fetchone()
    return dict(zip(
        ["total", "buys", "holds", "passes", "avg_score", "max_score", "unique_syms", "providers"],
        row
    ))


def print_metrics(data: dict, elapsed_s: float) -> None:
    t = data["total"] or 0
    b = data["buys"] or 0
    h = data["holds"] or 0
    p = data["passes"] or 0
    pct = lambda n: f"{n/t*100:.0f}%" if t else "—"
    print(
        f"[{datetime.utcnow().strftime('%H:%M:%S')}] "
        f"symbols={t}  BUY={b}({pct(b)}) HOLD={h}({pct(h)}) PASS={p}({pct(p)})  "
        f"avg={data['avg_score']}  max={data['max_score']}  "
        f"providers={data['providers']}  elapsed={elapsed_s/60:.1f}m"
    )


def launch_dixter(start: int, end: int, dry_run: bool) -> subprocess.Popen:
    """Launch local sweep on DIXTER."""
    cmd = [
        sys.executable, "-m", "cfd.sweep",
        "--watchlist", WATCHLIST,
        "--slice-start", str(start),
        "--slice-end",   str(end),
        "--concurrency", "2",
    ]
    if dry_run:
        cmd.append("--dry-run")
    env = os.environ.copy()
    env["OLLAMA_URL"]           = "http://localhost:11434"
    env["OLLAMA_MODEL"]         = "qwen2.5:3b"   # 3b fits fully in 8GB VRAM — 7b overflows to CPU
    env["PROMPT_FORMAT"]        = "toon"
    env["MT5_GATEWAY_URL"]      = os.getenv("MT5_GATEWAY_URL", "http://10.0.0.1:8001")
    env["FINNHUB_API_KEY"]      = os.getenv("FINNHUB_API_KEY", "")
    env["LLM_TIMEOUT_SECONDS"]  = "600"
    env["FETCH_TIMEOUT_SECONDS"] = "30"
    print(f"[DIXTER]    launching symbols {start}–{end}  (qwen2.5:7b GPU)")
    return subprocess.Popen(cmd, env=env)


def launch_dixterpc(start: int, end: int, dry_run: bool) -> subprocess.Popen:
    """Launch sweep on dixter-pc via SSH."""
    sweep_cmd = (
        DXPC_ENV +
        f"cd ~/cfd && git pull origin main --quiet; "
        f"python3 -m cfd.sweep "
        f"--watchlist {WATCHLIST} "
        f"--slice-start {start} --slice-end {end} "
        f"--concurrency 2"
    )
    if dry_run:
        sweep_cmd += " --dry-run"
    cmd = DXPC_SSH + [sweep_cmd]
    print(f"[dixter-pc] launching symbols {start}–{end}  (qwen2.5:7b GPU)")
    return subprocess.Popen(cmd)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-size", type=int, default=BATCH_SIZE)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--dixter-only", action="store_true", help="Skip dixter-pc")
    args = parser.parse_args()

    run_date = datetime.utcnow().strftime("%Y-%m-%d")
    t0 = time.time()
    last_reported = 0

    print(f"\n{'='*70}")
    print(f"CFD Universe Sweep — {run_date}")
    print(f"DIXTER:    symbols {DIXTER_SLICE[0]}–{DIXTER_SLICE[1]}  (~{(DIXTER_SLICE[1]-DIXTER_SLICE[0])*3.2/60:.0f} min)")
    if not args.dixter_only:
        print(f"dixter-pc: symbols {DIXTERPC_SLICE[0]}–{DIXTERPC_SLICE[1]}  (~{(DIXTERPC_SLICE[1]-DIXTERPC_SLICE[0])*13.2/60:.0f} min)")
    print(f"Metrics snapshot every {args.batch_size} symbols")
    print(f"{'='*70}\n")

    procs = []
    procs.append(launch_dixter(*DIXTER_SLICE, args.dry_run))
    if not args.dixter_only:
        procs.append(launch_dixterpc(*DIXTERPC_SLICE, args.dry_run))

    with psycopg.connect(DATABASE_URL) as conn:
        while any(p.poll() is None for p in procs):
            time.sleep(30)
            data = metrics(conn, run_date)
            total = data["total"] or 0
            if total >= last_reported + args.batch_size:
                print_metrics(data, time.time() - t0)
                last_reported = (total // args.batch_size) * args.batch_size

        # Final snapshot
        data = metrics(conn, run_date)

    for p in procs:
        p.wait()

    elapsed = time.time() - t0
    print(f"\n{'='*70}")
    print(f"COMPLETE — {elapsed/60:.1f} min")
    print_metrics(data, elapsed)

    # BUY signals
    if (data["buys"] or 0) > 0:
        print(f"\nTop BUY signals today:")
        with psycopg.connect(DATABASE_URL) as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT symbol, round(score::numeric,3), strategy, llm_provider
                    FROM cfd_research_runs
                    WHERE run_date = %s AND decision = 'BUY'
                    ORDER BY score DESC LIMIT 20
                """, (run_date,))
                for sym, score, strat, prov in cur.fetchall():
                    print(f"  {sym:<8} {score}  {strat}  ({prov})")


if __name__ == "__main__":
    main()

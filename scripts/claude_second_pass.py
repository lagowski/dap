"""claude_second_pass.py — deep-dive analysis on today's BUY decisions via Claude CLI.

Runs at 06:50 UTC after the local LLM sweep (06:00-06:40). For each top-N symbol
from today's sweep, calls the claude CLI directly as a subprocess (Mode B,
subscription budget) with an enriched prompt that includes:
  - Local LLM's 5-dimension scores and rationale (as context, not gospel)
  - Full raw_inputs (fundamentals, technicals with 60d history, news, sector)
  - Cross-symbol context (all today's BUY candidates ranked together)
  - Explicit strategy mandate (small-cap vs large-cap fit check)

Runs on any host where `claude` CLI is installed. Set CLAUDE_BRIDGE_HOST=user@host:port
to SSH to a faster machine (e.g. dixter@192.168.1.100:2222 for ~2× speedup).
Max 5 calls per day (CLAUDE_MAX_SYMBOLS env) to keep within reasonable usage.

Output:
  - Updates cfd_research_runs.claude_decision / claude_score / claude_rationale
  - Sends Telegram message with Claude's final verdict on BUY candidates
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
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
MAX_SYMBOLS      = int(os.getenv("CLAUDE_MAX_SYMBOLS", "5"))

# Claude subprocess helpers
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b[()][AB012]|\x1b[=>]")
_BOX_CHARS = set("─│╭╮╰╯┤├┬┴┼━┃┡┩┢┪")
_SPINNER_CHARS = set("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")
_NESTING_GUARDS = [
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION", "CLAUDE_CODE_PARENT_SESSION",
]


def _clean_claude_output(raw: str) -> str:
    text = _ANSI_RE.sub("", raw)
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s:
            lines.append(line); continue
        if all(c in _BOX_CHARS or c == " " for c in s): continue
        if all(c in _SPINNER_CHARS for c in s): continue
        if "Welcome back" in s or "Tips for getting started" in s: continue
        lines.append(line)
    return "\n".join(lines).strip()


def load_todays_buys(conn: psycopg.Connection) -> tuple[list[dict], int]:
    """Return top candidates from the MOST RECENT sweep for Claude second-pass review.

    CLAUDE_REVIEW_MODE controls selection:
      - 'buy_only' (default): only rows where decision='BUY' (original behaviour)
      - 'top_n': top N rows by score regardless of decision label (issue #77)

    CLAUDE_REVIEW_TOP_N: number of symbols to review in top_n mode (default 20).

    Uses the latest batch window (created_at > most_recent_run - 90 min) so stale
    rows from earlier sweeps today don't bleed into the analysis.
    """
    review_mode = os.getenv("CLAUDE_REVIEW_MODE", "buy_only").lower()
    top_n       = int(os.getenv("CLAUDE_REVIEW_TOP_N", "20"))

    with conn.cursor() as cur:
        cur.execute(
            "SELECT MAX(created_at) FROM cfd_research_runs WHERE run_date = CURRENT_DATE"
        )
        latest = cur.fetchone()[0]
        if not latest:
            return [], 0

        if review_mode == "top_n":
            # Count total qualifying rows before applying cap
            cur.execute(
                """SELECT COUNT(*) FROM cfd_research_runs
                   WHERE run_date = CURRENT_DATE
                     AND claude_decision IS NULL
                     AND created_at >= %s - INTERVAL '90 minutes'""",
                (latest,),
            )
            total_count = cur.fetchone()[0]

            # Route top N by score to Claude — works even when no symbol reaches BUY threshold
            cur.execute(
                """SELECT id, symbol, strategy, score,
                          fundamentals, news_sentiment, sector_momentum, technicals, risk,
                          rationale, raw_inputs
                   FROM cfd_research_runs
                   WHERE run_date = CURRENT_DATE
                     AND claude_decision IS NULL
                     AND created_at >= %s - INTERVAL '90 minutes'
                   ORDER BY score DESC
                   LIMIT %s""",
                (latest, min(top_n, MAX_SYMBOLS)),
            )
        else:
            # Count total qualifying BUY rows before applying cap
            cur.execute(
                """SELECT COUNT(*) FROM cfd_research_runs
                   WHERE run_date = CURRENT_DATE
                     AND decision = 'BUY'
                     AND claude_decision IS NULL
                     AND created_at >= %s - INTERVAL '90 minutes'""",
                (latest,),
            )
            total_count = cur.fetchone()[0]

            # Original: BUY-only mode
            cur.execute(
                """SELECT id, symbol, strategy, score,
                          fundamentals, news_sentiment, sector_momentum, technicals, risk,
                          rationale, raw_inputs
                   FROM cfd_research_runs
                   WHERE run_date = CURRENT_DATE
                     AND decision = 'BUY'
                     AND claude_decision IS NULL
                     AND created_at >= %s - INTERVAL '90 minutes'
                   ORDER BY score DESC
                   LIMIT %s""",
                (latest, MAX_SYMBOLS),
            )
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        if total_count > len(rows):
            logger.info("Cap: reviewing %d of %d qualifying signals (MAX_SYMBOLS=%d)",
                        len(rows), total_count, MAX_SYMBOLS)
        return rows, total_count


def build_claude_prompt(run: dict, all_buys: list[dict]) -> str:
    """Build an enriched prompt that includes Gemma4's analysis as context."""
    symbol   = run["symbol"]
    strategy = run["strategy"]
    score    = run["score"]
    raw      = run.get("raw_inputs") or {}

    # Strategy fit note
    fund = raw.get("fundamentals") or {}
    mktcap = fund.get("market_cap") or 0
    fit_note = ""
    if strategy == "small-cap" and mktcap > 50_000_000_000:
        fit_note = (
            f"\n⚠️ STRATEGY FIT: {symbol} is ${mktcap/1e9:.0f}B market cap — "
            f"large/mega-cap scored against small-cap mandate. "
            f"Is the risk/reward still compelling vs smaller alternatives?\n"
        )

    # Gemma4 prior
    gemma_summary = (
        f"Gemma4 preliminary score: {score:.3f} (BUY)\n"
        f"  fundamentals={run['fundamentals']:.2f} news={run['news_sentiment']:.2f} "
        f"sector={run['sector_momentum']:.2f} tech={run['technicals']:.2f} risk={run['risk']:.2f}\n"
        f"  Gemma4 rationale: {run['rationale']}\n"
    )

    # Cross-symbol context
    peers = [f"{r['symbol']}({r['score']:.2f})" for r in all_buys if r['symbol'] != symbol]
    peer_ctx = f"Other BUY candidates today: {', '.join(peers)}\n" if peers else ""

    prompt = (
        f"You are a senior financial analyst reviewing a CFD trading signal.\n"
        f"Strategy: {strategy}\n"
        f"{fit_note}"
        f"\n{gemma_summary}"
        f"{peer_ctx}"
        f"\nFull research data for {symbol}:\n"
        f"{json.dumps(raw, indent=2, default=str)}\n\n"
        f"Task: Independently evaluate whether {symbol} is a genuine BUY signal "
        f"for the {strategy} strategy. Challenge Gemma4's assessment where warranted.\n\n"
        f"Return ONLY valid JSON:\n"
        f'{{"decision": "BUY or HOLD or PASS", '
        f'"score": 0.0, '
        f'"confidence": "HIGH or MEDIUM or LOW", '
        f'"rationale": "3-4 sentences with specific data points and any disagreement with Gemma4", '
        f'"vs_gemma4": "agrees / upgrades / downgrades", '
        f'"key_concern": "single most important risk or red flag"}}'
    )
    return prompt


_MAX_RETRIES = 2


def call_bridge(prompt: str) -> dict | None:
    """Call claude CLI directly via subprocess (Mode B, subscription budget).

    Set CLAUDE_BRIDGE_HOST=user@host:port to run on a remote machine via SSH.
    Example: CLAUDE_BRIDGE_HOST=dixter@192.168.1.100:2222 (dixter-pc, ~2× faster).
    Defaults to running locally. Retries up to _MAX_RETRIES times on failure.
    """
    bridge_host = os.getenv("CLAUDE_BRIDGE_HOST", "")
    env = os.environ.copy()
    for k in _NESTING_GUARDS:
        env.pop(k, None)

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            if bridge_host:
                user_host, _, port_str = bridge_host.rpartition(":")
                port = int(port_str) if port_str.isdigit() else 22
                prompt_escaped = prompt.replace("'", "'\\''")
                # cd /tmp so no CLAUDE.md in cwd overrides Claude's behaviour
                ssh_cmd = (
                    f"cd /tmp && echo '{prompt_escaped}' | "
                    f"claude --allowedTools '' --max-turns 1"
                )
                proc = subprocess.run(
                    ["ssh", "-p", str(port), user_host, ssh_cmd],
                    capture_output=True, text=True, timeout=180,
                )
            else:
                proc = subprocess.run(
                    ["claude", "--allowedTools", "", "--max-turns", "1"],
                    input=prompt,
                    capture_output=True, text=True, env=env,
                    cwd="/tmp",  # neutral cwd — no CLAUDE.md to override analyst behaviour
                    timeout=180,
                )

            raw_text = _clean_claude_output(proc.stdout + proc.stderr)
            m = re.search(r"\{.*\}", raw_text, re.DOTALL)
            if m:
                return json.loads(m.group(0))
            logger.warning(
                "Claude: no JSON in output (attempt %d/%d) — first 200 chars: %s",
                attempt, _MAX_RETRIES, raw_text[:200],
            )
        except Exception as exc:
            logger.error("Claude subprocess call failed (attempt %d/%d): %s",
                         attempt, _MAX_RETRIES, exc)

    return None


def save_result(conn: psycopg.Connection, run_id: int, result: dict) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """UPDATE cfd_research_runs
               SET claude_decision  = %s,
                   claude_score     = %s,
                   claude_rationale = %s,
                   claude_at        = NOW()
               WHERE id = %s""",
            (
                result.get("decision"),
                result.get("score"),
                json.dumps({
                    "rationale":   result.get("rationale"),
                    "vs_gemma4":   result.get("vs_gemma4"),
                    "key_concern": result.get("key_concern"),
                    "confidence":  result.get("confidence"),
                }),
                run_id,
            ),
        )
    conn.commit()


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


def score_emoji(s: float) -> str:
    return "🟢" if s >= 0.70 else "🟡" if s >= 0.50 else "🔴"


def main() -> None:
    with psycopg.connect(DATABASE_URL) as conn:
        buys, total_available = load_todays_buys(conn)

    if not buys:
        logger.info("No BUY decisions today or all already analysed by Claude")
        return

    logger.info("Claude deep-dive on %d BUY signals: %s",
                len(buys), [r["symbol"] for r in buys])

    attempted = len(buys)
    results = []
    errors = 0
    for run in buys:
        symbol = run["symbol"]
        logger.info("Calling Claude for %s (local LLM score=%.3f)...", symbol, run["score"])
        prompt = build_claude_prompt(run, buys)
        result = call_bridge(prompt)
        if not result:
            logger.warning("No result for %s after %d retries — skipping", symbol, _MAX_RETRIES)
            errors += 1
            continue

        with psycopg.connect(DATABASE_URL) as conn:
            save_result(conn, run["id"], result)

        results.append((run, result))
        logger.info("%s → Claude: %s %.3f (%s vs Gemma4)",
                    symbol, result.get("decision"), result.get("score", 0),
                    result.get("vs_gemma4", "?"))

    reviewed = len(results)
    error_suffix = f" ({errors} errored)" if errors else ""
    cap_note = (f" (reviewed top {len(buys)} of {total_available} signals — cap)"
                if total_available > len(buys) else "")

    if not results:
        return

    # Split into confirmed BUYs vs downgrades
    confirmed = [(run, r) for run, r in results if r.get("decision") == "BUY"]

    if not confirmed:
        send_telegram(
            f"🤖 Claude reviewed {reviewed}/{attempted} Gemma4 BUY signal"
            f"{'s' if reviewed != 1 else ''}{error_suffix} — 0 confirmed. No action today."
            f"{cap_note}"
        )
        logger.info("Claude: 0/%d signals confirmed as BUY", reviewed)
        return

    # Only show confirmed BUYs
    lines = [f"🤖 Claude confirmed BUYs — {date.today()} ({len(confirmed)}/{reviewed} signals{error_suffix}){cap_note}\n"]
    for run, r in sorted(confirmed, key=lambda x: x[1].get("score", 0), reverse=True):
        sym    = run["symbol"]
        g_sc   = run["score"]
        c_sc   = r.get("score", 0.0)
        conf   = r.get("confidence", "?")
        concern = r.get("key_concern", "")
        emoji  = score_emoji(c_sc)
        lines.append(
            f"{emoji} {sym}  Gemma4:{g_sc:.2f} ✓ Claude:{c_sc:.2f} BUY ({conf})\n"
            + (f"   ⚠️ {concern}" if concern else "")
        )

    send_telegram("\n".join(lines))


if __name__ == "__main__":
    main()

"""experiment_claude_subprocess.py — Test calling claude CLI directly as subprocess.

Mirrors what call_bridge() does today (POST to :3580/ask), but uses the claude
CLI instead of an HTTP server. Tests both local and remote (dixter-pc via SSH).

Usage:
  python scripts/experiment_claude_subprocess.py           # local DIXTER WSL
  python scripts/experiment_claude_subprocess.py --remote  # via SSH to dixter-pc
  python scripts/experiment_claude_subprocess.py --mode a  # Mode A (stream-json)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

# ── ANSI / box-char cleanup (from CLAUDE_BRIDGE.md) ──────────────────────────
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]|\x1b[()][AB012]|\x1b[=>]")
_BOX_CHARS = set("─│╭╮╰╯┤├┬┴┼━┃┡┩┢┪")
_SPINNER_CHARS = set("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏")

def clean_output(raw: str) -> str:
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


def parse_stream_json(stdout: str) -> dict:
    """Parse Mode A JSON-Lines output into content + metadata."""
    texts, cost_usd = [], 0.0
    for line in stdout.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if ev.get("type") == "assistant":
            for block in ev.get("message", {}).get("content", []):
                if block.get("type") == "text" and block.get("text"):
                    texts.append(block["text"])
        elif ev.get("type") == "result":
            cost_usd = ev.get("total_cost_usd", 0.0) or 0.0
    return {"content": "\n\n".join(texts).strip(), "cost_usd": cost_usd}


# ── Build env without nesting guards ─────────────────────────────────────────
_NESTING_GUARDS = [
    "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_SESSION", "CLAUDE_CODE_PARENT_SESSION",
]

def clean_env() -> dict:
    env = os.environ.copy()
    for k in _NESTING_GUARDS:
        env.pop(k, None)
    return env


# ── Mode B: stdin-pipe (subscription budget) ─────────────────────────────────
def call_claude_mode_b(prompt: str, timeout: int = 120) -> tuple[str, float]:
    """Call claude CLI via stdin-pipe. Returns (raw_text, elapsed_seconds)."""
    t0 = time.perf_counter()
    result = subprocess.run(
        ["claude",
         "--dangerously-skip-permissions",
         "--allowedTools", "",
         "--max-turns", "1"],
        input=prompt,
        capture_output=True,
        text=True,
        env=clean_env(),
        timeout=timeout,
    )
    elapsed = time.perf_counter() - t0
    raw = result.stdout + result.stderr
    return clean_output(raw), elapsed


# ── Mode A: --print - stream-json (uses $200/month credit after June 15) ──────
def call_claude_mode_a(prompt: str, timeout: int = 120) -> tuple[str, float, float]:
    """Call claude CLI via --print. Returns (raw_text, elapsed_seconds, cost_usd)."""
    t0 = time.perf_counter()
    result = subprocess.run(
        ["claude",
         "--print", "-",
         "--output-format", "stream-json",
         "--verbose",
         "--dangerously-skip-permissions",
         "--allowedTools", "",
         "--max-turns", "1"],
        input=prompt,
        capture_output=True,
        text=True,
        env=clean_env(),
        timeout=timeout,
    )
    elapsed = time.perf_counter() - t0
    parsed = parse_stream_json(result.stdout)
    return parsed["content"], elapsed, parsed["cost_usd"]


# ── Mode B over SSH to dixter-pc ──────────────────────────────────────────────
def call_claude_remote_mode_b(prompt: str, host: str = "192.168.1.100",
                               port: int = 2222, timeout: int = 180) -> tuple[str, float]:
    """SSH to dixter-pc and run claude there (has --dangerously-skip-permissions)."""
    t0 = time.perf_counter()
    # Escape prompt for shell
    prompt_escaped = prompt.replace("'", "'\\''")
    ssh_cmd = (
        f"echo '{prompt_escaped}' | "
        f"claude --dangerously-skip-permissions --allowedTools '' --max-turns 1"
    )
    result = subprocess.run(
        ["ssh", "-p", str(port), f"dixter@{host}", ssh_cmd],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.perf_counter() - t0
    raw = result.stdout + result.stderr
    return clean_output(raw), elapsed


# ── Test prompt (minimal CFD second-pass style) ───────────────────────────────
TEST_PROMPT = """You are a senior financial analyst reviewing a CFD trading signal.
Strategy: small-cap

Qwen2.5 preliminary score: 0.612 (BUY)
  fundamentals=0.56 news=0.62 sector=0.55 tech=0.68 risk=0.45
  Qwen2.5 rationale: AMD shows strong momentum with RSI at 42.3, PE ratio of 31.2x reasonable for semiconductor sector, revenue growth 12.7% YoY.

Full research data for AMD:
{"fundamentals": {"eps": 3.21, "pe_ratio": 31.2, "revenue_growth_yoy": 12.7, "market_cap": 48000000000}, "technicals": {"rsi_14": 42.3, "pct_change_60d": -8.4}}

Task: Independently evaluate whether AMD is a genuine BUY signal for the small-cap strategy. Challenge Qwen2.5 assessment where warranted.

Return ONLY valid JSON (no markdown, no explanation):
{"decision": "BUY or HOLD or PASS", "score": 0.0, "confidence": "HIGH or MEDIUM or LOW", "rationale": "2-3 sentences with specific data points", "vs_qwen": "agrees / upgrades / downgrades", "key_concern": "single most important risk"}"""


def extract_json(text: str) -> dict | None:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.MULTILINE)
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def print_result(label: str, text: str, elapsed: float, cost: float | None = None) -> None:
    print(f"\n{'='*60}")
    print(f"  {label}  ({elapsed:.1f}s{f'  ${cost:.4f}' if cost else ''})")
    print(f"{'='*60}")
    parsed = extract_json(text)
    if parsed:
        print(f"  ✓ Valid JSON")
        print(f"  decision   : {parsed.get('decision')}")
        print(f"  score      : {parsed.get('score')}")
        print(f"  confidence : {parsed.get('confidence')}")
        print(f"  vs_qwen    : {parsed.get('vs_qwen')}")
        print(f"  rationale  : {parsed.get('rationale', '')[:120]}")
        print(f"  key_concern: {parsed.get('key_concern', '')[:80]}")
    else:
        print(f"  ✗ No valid JSON found")
        print(f"  --- raw output (first 600 chars) ---")
        print(text[:600])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["a", "b"], default="b",
                        help="Mode A = stream-json (credit), B = stdin-pipe (subscription)")
    parser.add_argument("--remote", action="store_true",
                        help="Run on dixter-pc via SSH instead of locally")
    parser.add_argument("--host", default="192.168.1.100")
    parser.add_argument("--port", type=int, default=2222)
    args = parser.parse_args()

    print(f"Claude subprocess experiment")
    print(f"  mode   : {'A (stream-json, credit)' if args.mode == 'a' else 'B (stdin-pipe, subscription)'}")
    print(f"  target : {'dixter-pc via SSH' if args.remote else 'local (DIXTER WSL)'}")
    print(f"  prompt : {len(TEST_PROMPT)} chars / ~{len(TEST_PROMPT)//4} tokens")

    if args.remote:
        print("\nSSH-ing to dixter-pc (Mode B)...")
        text, elapsed = call_claude_remote_mode_b(TEST_PROMPT, args.host, args.port)
        print_result("Remote dixter-pc — Mode B", text, elapsed)
    elif args.mode == "a":
        print("\nRunning Mode A locally...")
        text, elapsed, cost = call_claude_mode_a(TEST_PROMPT)
        print_result("Local — Mode A (stream-json)", text, elapsed, cost)
    else:
        print("\nRunning Mode B locally...")
        text, elapsed = call_claude_mode_b(TEST_PROMPT)
        print_result("Local — Mode B (stdin-pipe)", text, elapsed)


if __name__ == "__main__":
    main()

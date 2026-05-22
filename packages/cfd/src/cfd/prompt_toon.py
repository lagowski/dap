"""TOON-encoded prompt builder for CFD scoring.

TOON (Token-Oriented Object Notation) uses YAML-style key:value for scalars
and CSV-style {header}:rows for uniform arrays. ~40-60% fewer tokens than
indent=2 JSON for the same data — critical for CPU inference on Contabos.

Reference: https://github.com/toon-format/toon
"""

from __future__ import annotations

import json
import math


# ---------------------------------------------------------------------------
# Number formatters
# ---------------------------------------------------------------------------

def _fmt_cap(v: float | None) -> str:
    """Format market cap as 1.2B / 450M / 12K."""
    if v is None:
        return "null"
    if abs(v) >= 1e9:
        return f"{v/1e9:.2f}B"
    if abs(v) >= 1e6:
        return f"{v/1e6:.1f}M"
    if abs(v) >= 1e3:
        return f"{v/1e3:.1f}K"
    return str(int(v))


def _fmt_pct(v: float | None, *, already_pct: bool = False) -> str:
    """Format a decimal ratio as percentage string: 0.102 → '+10.2%'."""
    if v is None:
        return "null"
    val = v if already_pct else v * 100
    sign = "+" if val >= 0 else ""
    return f"{sign}{val:.1f}%"


def _fmt_f(v: float | None, decimals: int = 2) -> str:
    if v is None:
        return "null"
    if math.isnan(v) or math.isinf(v):
        return "null"
    return f"{v:.{decimals}f}"


# ---------------------------------------------------------------------------
# Section encoders
# ---------------------------------------------------------------------------

def _encode_fundamentals(fund: dict) -> str:
    if not fund:
        return "fundamentals: no_data\n"

    lines = ["fundamentals:"]
    lines.append(
        f"  price:{_fmt_f(fund.get('price'))}  market_cap:{_fmt_cap(fund.get('market_cap'))}"
        f"  sector:{fund.get('sector','?')}  industry:{fund.get('industry','?')}"
    )
    lines.append(
        f"  eps:{_fmt_f(fund.get('eps'))}  pe_ratio:{_fmt_f(fund.get('pe_ratio'))}"
        f"  profit_margin:{_fmt_pct(fund.get('profit_margin'))}"
    )
    lines.append(
        f"  revenue_growth:{_fmt_pct(fund.get('revenue_growth_yoy'))}"
        f"  earnings_growth:{_fmt_pct(fund.get('earnings_growth_yoy'))}"
    )
    lines.append(
        f"  roe:{_fmt_pct(fund.get('roe'))}  debt_equity:{_fmt_f(fund.get('debt_equity'))}"
        f"  current_ratio:{_fmt_f(fund.get('current_ratio'))}"
    )
    lines.append(
        f"  free_cash_flow:{_fmt_cap(fund.get('free_cash_flow'))}"
        f"  float_shares:{_fmt_cap(fund.get('float_shares'))}"
    )
    return "\n".join(lines) + "\n"


def _encode_technicals(tech: dict) -> str:
    if not tech:
        return "technicals: no_data\n"

    hist = tech.get("price_history_60d") or []
    lines = ["technicals:"]
    lines.append(
        f"  rsi_14:{_fmt_f(tech.get('rsi_14'))}  macd:{_fmt_f(tech.get('macd_signal'))}"
        f"  pct_60d:{_fmt_pct(tech.get('pct_change_60d'), already_pct=True)}"
        f"  vs_50sma:{_fmt_pct(tech.get('price_vs_50sma'), already_pct=True)}"
        f"  vs_200sma:{_fmt_pct(tech.get('price_vs_200sma'), already_pct=True)}"
    )

    if hist:
        # Use close+volume only — open/high/low add tokens without scoring value
        has_vol = any("volume" in row for row in hist)
        if has_vol:
            lines.append(f"price_history[{len(hist)}]{{week,close,volume}}:")
            for row in hist:
                vol = _fmt_cap(row.get("volume"))
                lines.append(f"  {row.get('week','?')},{_fmt_f(row.get('close'))},{vol}")
        else:
            lines.append(f"price_history[{len(hist)}]{{week,close}}:")
            for row in hist:
                lines.append(f"  {row.get('week','?')},{_fmt_f(row.get('close'))}")

    return "\n".join(lines) + "\n"


def _encode_sector(sector: dict) -> str:
    if not sector:
        return ""
    return (
        f"sector:"
        f"  etf:{sector.get('sector_etf','?')}"
        f"  return_30d:{_fmt_pct(sector.get('etf_return_30d'))}"
        f"  rel_strength:{_fmt_pct(sector.get('relative_strength'))}\n"
    )


def _encode_sentiment(sent: dict) -> str:
    if not sent:
        return ""
    score = sent.get("score")
    return (
        f"sentiment:"
        f"  score:{'null' if score is None else _fmt_f(score)}"
        f"  articles:{sent.get('articles', 0)}\n"
    )


def _encode_news(news: list) -> str:
    if not news:
        return ""
    lines = [f"news[{len(news)}]{{headline}}:"]
    for item in news:
        headline = str(item.get("headline", "")).replace("\n", " ").strip()
        lines.append(f"  {headline}")
    return "\n".join(lines) + "\n"


def _encode_analyst_actions(actions: list) -> str:
    """Encode analyst upgrades/downgrades as CSV-style TOON section."""
    if not actions:
        return ""
    lines = [f"analyst_actions[{len(actions)}]{{firm,action,rating,target}}:"]
    for item in actions:
        firm = str(item.get("firm", "?")).replace(",", ";")
        action = str(item.get("action", "?"))
        rating = str(item.get("rating", "?")).replace(",", ";")
        target = str(item.get("price_target", "?"))
        lines.append(f"  {firm},{action},{rating},{target}")
    return "\n".join(lines) + "\n"


def _encode_market_signal(signal: dict) -> str:
    """Encode aggregated market_events macro signal as a compact TOON section.

    Only emitted when macro_risk is MEDIUM or HIGH — avoids token waste on
    LOW-risk quiet periods.
    """
    if not signal or signal.get("macro_risk") == "LOW":
        return ""
    risk      = signal.get("macro_risk", "LOW")
    net_dir   = signal.get("net_direction", 0.0)
    crit      = signal.get("critical_count", 0)
    bear      = signal.get("bearish_count", 0)
    bull      = signal.get("bullish_count", 0)
    eu        = signal.get("eu_impacted", False)
    us        = signal.get("us_impacted", False)
    key       = "; ".join((signal.get("key_events") or [])[:2])
    lines = [
        f"market_signal{{risk={risk},net={net_dir:+.2f},"
        f"critical={crit},bearish={bear},bullish={bull},"
        f"eu={int(eu)},us={int(us)}}}:"
    ]
    if key:
        lines.append(f"  {key[:120]}")
    return "\n".join(lines) + "\n"


def _encode_macro_context(events: list) -> str:
    """Encode macro calendar events as CSV-style TOON section."""
    if not events:
        return ""
    lines = [f"macro[{len(events)}]{{event,date,impact}}:"]
    for item in events:
        event = str(item.get("event", "?")).replace(",", ";")
        date = str(item.get("date", "?"))
        impact = str(item.get("impact", "low"))
        lines.append(f"  {event},{date},{impact}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Token-budget allocation strategy
# ---------------------------------------------------------------------------
# Total budget: 500 tokens ≈ 2000 chars (chars/4 heuristic).
#
# Per-section char caps — each section is individually truncated to its cap
# before assembly. If the assembled total still exceeds TOTAL_CHAR_BUDGET,
# sections are *dropped entirely* in priority order (lowest priority first)
# until the total fits. This ensures core data (fundamentals, technicals)
# is never lost while variable enrichment sections degrade gracefully.
#
# Priority tiers (highest = kept longest):
#   1. fundamentals, technicals  — core scoring inputs, never dropped
#   2. sector, sentiment         — important context
#   3. news                      — variable, trimmable
#   4. analyst_actions           — useful but dispensable
#   5. macro                     — lowest priority, dropped first

TOTAL_CHAR_BUDGET = 2000

# (char_cap, drop_priority) — lower priority number = dropped first
_SECTION_LIMITS: dict[str, tuple[int, int]] = {
    "fundamentals":    (400, 10),   # core — never dropped
    "technicals":      (500, 10),   # core — never dropped
    "sector":          (160, 8),
    "sentiment":       (120, 8),
    "news":            (320, 5),
    "analyst_actions": (280, 3),
    "macro":           (200, 1),    # dropped first when over budget
}


def _truncate_section(text: str, max_chars: int) -> str:
    """Truncate a TOON section to fit within *max_chars*.

    Keeps the header line and as many complete data lines as fit.
    """
    if len(text) <= max_chars:
        return text
    lines = text.split("\n")
    result = lines[0] + "\n"
    for line in lines[1:]:
        candidate = result + line + "\n"
        if len(candidate) > max_chars:
            break
        result = candidate
    return result


def _truncate_to_budget(
    sections: list[tuple[str, str]],
    budget: int = TOTAL_CHAR_BUDGET,
) -> str:
    """Assemble sections within *budget* chars using priority-ordered dropping.

    Each section is first truncated to its per-section cap. If the total still
    exceeds *budget*, sections are dropped in ascending priority order (lowest
    priority value first) until the total fits. Sections with equal priority
    are dropped largest-first to reclaim the most space.
    """
    # Step 1: per-section truncation
    capped: list[tuple[str, str, int]] = []  # (name, text, priority)
    for name, text in sections:
        if not text:
            continue
        char_cap, priority = _SECTION_LIMITS.get(name, (300, 5))
        capped.append((name, _truncate_section(text, char_cap), priority))

    # Step 2: check total
    total = sum(len(t) for _, t, _ in capped)
    if total <= budget:
        return "".join(t for _, t, _ in capped)

    # Step 3: drop sections by ascending priority, then largest first within tier
    droppable = sorted(
        [(i, name, priority, len(text))
         for i, (name, text, priority) in enumerate(capped)],
        key=lambda x: (x[2], -x[3]),  # low priority first, then largest
    )

    dropped: set[int] = set()
    for idx, _name, _prio, _size in droppable:
        if total <= budget:
            break
        dropped.add(idx)
        total -= _size

    return "".join(
        text for i, (_, text, _) in enumerate(capped) if i not in dropped
    )


def encode_raw_inputs(raw_inputs: dict) -> str:
    """Encode raw_inputs as TOON. Returns compact string for prompt injection.

    Applies per-section truncation then priority-ordered dropping to stay
    within the 500-token (≈2000 char) budget.
    """
    sections = [
        ("fundamentals", _encode_fundamentals(raw_inputs.get("fundamentals") or {})),
        ("technicals", _encode_technicals(raw_inputs.get("technicals") or {})),
        ("sector", _encode_sector(raw_inputs.get("sector") or {})),
        ("sentiment", _encode_sentiment(raw_inputs.get("sentiment") or {})),
        ("news", _encode_news(raw_inputs.get("news") or [])),
        ("analyst_actions", _encode_analyst_actions(
            raw_inputs.get("analyst_actions") or []
        )),
        ("macro", _encode_macro_context(
            raw_inputs.get("macro_context") or []
        )),
        ("market_signal", _encode_market_signal(
            raw_inputs.get("market_signal") or {}
        )),
    ]

    return _truncate_to_budget(sections)


def token_estimate(text: str) -> int:
    """Rough token count: chars / 4."""
    return len(text) // 4

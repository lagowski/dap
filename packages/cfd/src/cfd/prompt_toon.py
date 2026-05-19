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


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def encode_raw_inputs(raw_inputs: dict) -> str:
    """Encode raw_inputs as TOON. Returns compact string for prompt injection."""
    parts = [
        _encode_fundamentals(raw_inputs.get("fundamentals") or {}),
        _encode_technicals(raw_inputs.get("technicals") or {}),
        _encode_sector(raw_inputs.get("sector") or {}),
        _encode_sentiment(raw_inputs.get("sentiment") or {}),
        _encode_news(raw_inputs.get("news") or []),
    ]
    return "".join(p for p in parts if p)


def token_estimate(text: str) -> int:
    """Rough token count: chars / 4."""
    return len(text) // 4

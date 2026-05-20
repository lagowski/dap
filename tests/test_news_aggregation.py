"""Integration tests for multi-source news aggregation and TOON encoding."""

from __future__ import annotations

from cfd.prompt_toon import encode_raw_inputs, token_estimate


# ---------------------------------------------------------------------------
# Fixtures — representative raw_inputs
# ---------------------------------------------------------------------------

def _full_raw_inputs(
    n_news: int = 5,
    n_analyst: int = 5,
    n_macro: int = 5,
) -> dict:
    """Build a full raw_inputs dict with all sources populated."""
    return {
        "fundamentals": {
            "price": 10.5,
            "market_cap": 8_000_000_000,
            "sector": "Financial Services",
            "industry": "Credit Services",
            "eps": 0.12,
            "pe_ratio": 87.5,
            "profit_margin": 0.05,
            "revenue_growth_yoy": 0.30,
            "earnings_growth_yoy": 0.50,
            "roe": 0.04,
            "debt_equity": 150.0,
            "current_ratio": 1.2,
            "free_cash_flow": 200_000_000,
            "float_shares": 900_000_000,
        },
        "technicals": {
            "rsi_14": 58.2,
            "macd_signal": 0.15,
            "pct_change_60d": 12.5,
            "price_vs_50sma": 3.2,
            "price_vs_200sma": 15.1,
            "price_history_60d": [
                {"week": f"W{i}", "close": 10.0 + i * 0.1}
                for i in range(8)
            ],
        },
        "sector": {
            "sector_etf": "XLF",
            "etf_return_30d": 0.02,
            "relative_strength": 0.05,
        },
        "sentiment": {
            "score": 0.65,
            "articles": 12,
        },
        "news": [
            {"headline": f"News headline number {i} about SOFI stock"}
            for i in range(n_news)
        ],
        "analyst_actions": [
            {
                "firm": f"Firm{i}",
                "action": "Upgrade",
                "rating": "Buy",
                "price_target": f"${15 + i}",
                "date": f"2026-05-{15 + i}",
            }
            for i in range(n_analyst)
        ],
        "macro_context": [
            {
                "event": f"Macro Event {i}",
                "date": f"May {20 + i}",
                "impact": ["high", "medium", "low"][i % 3],
            }
            for i in range(n_macro)
        ],
    }


# ---------------------------------------------------------------------------
# Analyst actions section
# ---------------------------------------------------------------------------


def test_encode_raw_inputs_includes_analyst_actions_section():
    raw = _full_raw_inputs()
    output = encode_raw_inputs(raw)
    assert "analyst_actions" in output


def test_encode_raw_inputs_analyst_actions_contains_firm():
    raw = _full_raw_inputs()
    output = encode_raw_inputs(raw)
    assert "Firm0" in output


# ---------------------------------------------------------------------------
# Macro context section
# ---------------------------------------------------------------------------


def test_encode_raw_inputs_includes_macro_context_section():
    raw = _full_raw_inputs()
    output = encode_raw_inputs(raw)
    assert "macro" in output


def test_encode_raw_inputs_macro_contains_event():
    raw = _full_raw_inputs()
    output = encode_raw_inputs(raw)
    assert "Macro Event" in output


# ---------------------------------------------------------------------------
# Token budget
# ---------------------------------------------------------------------------


def test_aggregated_toon_stays_under_500_tokens():
    raw = _full_raw_inputs(n_news=5, n_analyst=5, n_macro=5)
    output = encode_raw_inputs(raw)
    tokens = token_estimate(output)
    assert tokens <= 500, f"Token count {tokens} exceeds 500 budget"


def test_toon_truncates_sections_to_respect_500_token_budget():
    """Oversized inputs still stay within budget after truncation."""
    raw = _full_raw_inputs(n_news=50, n_analyst=20, n_macro=10)
    output = encode_raw_inputs(raw)
    tokens = token_estimate(output)
    assert tokens <= 500, f"Token count {tokens} exceeds 500 budget"


# ---------------------------------------------------------------------------
# Empty sources
# ---------------------------------------------------------------------------


def test_encode_raw_inputs_no_analyst_actions():
    raw = _full_raw_inputs()
    raw["analyst_actions"] = []
    output = encode_raw_inputs(raw)
    assert "analyst_actions" not in output


def test_encode_raw_inputs_no_macro_context():
    raw = _full_raw_inputs()
    raw["macro_context"] = []
    output = encode_raw_inputs(raw)
    # "macro" appears in "macro_context" key name, but should not appear as section
    assert "macro[" not in output

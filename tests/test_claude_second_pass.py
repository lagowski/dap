"""Tests for scripts/claude_second_pass.py — load_todays_buys return shape, cap logging, Telegram cap note."""

from __future__ import annotations

from datetime import datetime
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_COLS = [
    "id", "symbol", "strategy", "score",
    "fundamentals", "news_sentiment", "sector_momentum", "technicals", "risk",
    "rationale", "raw_inputs",
]

_COL_DESC = [(c,) for c in _COLS]


def _make_row(symbol: str, score: float = 0.75, row_id: int = 1):
    return (row_id, symbol, "small-cap", score, 0.8, 0.7, 0.6, 0.5, 0.4, "good", {})


def _mock_cursor(count_value: int, rows: list[tuple]):
    """Return a mock cursor whose execute/fetchone/fetchall follow the expected call pattern."""
    cur = MagicMock()
    results = iter([
        (datetime(2026, 1, 1, 6, 0),),   # MAX(created_at)
        (count_value,),                    # COUNT(*)
    ])
    cur.fetchone = MagicMock(side_effect=lambda: next(results))
    cur.fetchall = MagicMock(return_value=rows)
    cur.description = _COL_DESC
    return cur


# ---------------------------------------------------------------------------
# load_todays_buys tests
# ---------------------------------------------------------------------------


def test_load_todays_buys_returns_tuple():
    """load_todays_buys returns (list[dict], int) with correct total count."""
    rows = [_make_row("RKLB"), _make_row("SOFI", 0.70, 2)]
    cur = _mock_cursor(count_value=8, rows=rows)
    conn = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    from scripts.claude_second_pass import load_todays_buys

    buys, total = load_todays_buys(conn)
    assert isinstance(buys, list)
    assert isinstance(total, int)
    assert len(buys) == 2
    assert total == 8
    assert buys[0]["symbol"] == "RKLB"


def test_load_todays_buys_empty_returns_tuple():
    """Early return when no sweep today gives ([], 0)."""
    cur = MagicMock()
    cur.fetchone = MagicMock(return_value=(None,))
    conn = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    from scripts.claude_second_pass import load_todays_buys

    buys, total = load_todays_buys(conn)
    assert buys == []
    assert total == 0


def test_load_todays_buys_cap_hit_logs(caplog):
    """When total > returned rows, a cap log line is emitted."""
    rows = [_make_row("RKLB")]
    cur = _mock_cursor(count_value=3, rows=rows)
    conn = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    import logging
    from scripts.claude_second_pass import load_todays_buys

    with caplog.at_level(logging.INFO, logger="scripts.claude_second_pass"):
        buys, total = load_todays_buys(conn)

    assert total == 3
    assert len(buys) == 1
    assert any("Cap: reviewing 1 of 3 qualifying signals" in r.message for r in caplog.records)


def test_load_todays_buys_no_cap_no_log(caplog):
    """When total == returned rows, no cap log line is emitted."""
    rows = [_make_row("RKLB"), _make_row("SOFI", 0.70, 2)]
    cur = _mock_cursor(count_value=2, rows=rows)
    conn = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    import logging
    from scripts.claude_second_pass import load_todays_buys

    with caplog.at_level(logging.INFO, logger="scripts.claude_second_pass"):
        buys, total = load_todays_buys(conn)

    assert total == 2
    assert len(buys) == 2
    assert not any("Cap:" in r.message for r in caplog.records)


# ---------------------------------------------------------------------------
# Telegram cap note tests
# ---------------------------------------------------------------------------


@patch("scripts.claude_second_pass.send_telegram")
@patch("scripts.claude_second_pass.call_bridge", return_value=None)
@patch("scripts.claude_second_pass.load_todays_buys")
@patch("scripts.claude_second_pass.psycopg")
def test_telegram_no_confirmed_includes_cap_note(mock_pg, mock_load, mock_bridge, mock_tg):
    """When cap is hit and 0 confirmed, the Telegram message includes the cap note."""
    mock_load.return_value = (
        [{"id": 1, "symbol": "RKLB", "strategy": "small-cap", "score": 0.75,
          "fundamentals": 0.8, "news_sentiment": 0.7, "sector_momentum": 0.6,
          "technicals": 0.5, "risk": 0.4, "rationale": "ok", "raw_inputs": {}}],
        8,
    )
    # call_bridge returns a non-BUY result
    mock_bridge.return_value = {"decision": "HOLD", "score": 0.4, "vs_gemma4": "downgrades"}
    mock_conn = MagicMock()
    mock_pg.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_pg.connect.return_value.__exit__ = MagicMock(return_value=False)

    from scripts.claude_second_pass import main
    main()

    mock_tg.assert_called_once()
    msg = mock_tg.call_args[0][0]
    assert "reviewed top 1 of 8 signals — cap" in msg


@patch("scripts.claude_second_pass.send_telegram")
@patch("scripts.claude_second_pass.call_bridge")
@patch("scripts.claude_second_pass.load_todays_buys")
@patch("scripts.claude_second_pass.psycopg")
def test_telegram_confirmed_includes_cap_note(mock_pg, mock_load, mock_bridge, mock_tg):
    """When cap is hit and there are confirmed BUYs, the header includes the cap note."""
    mock_load.return_value = (
        [{"id": 1, "symbol": "RKLB", "strategy": "small-cap", "score": 0.75,
          "fundamentals": 0.8, "news_sentiment": 0.7, "sector_momentum": 0.6,
          "technicals": 0.5, "risk": 0.4, "rationale": "ok", "raw_inputs": {}}],
        8,
    )
    mock_bridge.return_value = {
        "decision": "BUY", "score": 0.80, "confidence": "HIGH",
        "vs_gemma4": "agrees", "key_concern": "none", "rationale": "strong",
    }
    mock_conn = MagicMock()
    mock_pg.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_pg.connect.return_value.__exit__ = MagicMock(return_value=False)

    from scripts.claude_second_pass import main
    main()

    mock_tg.assert_called_once()
    msg = mock_tg.call_args[0][0]
    assert "reviewed top 1 of 8 signals — cap" in msg


@patch("scripts.claude_second_pass.send_telegram")
@patch("scripts.claude_second_pass.call_bridge")
@patch("scripts.claude_second_pass.load_todays_buys")
@patch("scripts.claude_second_pass.psycopg")
def test_telegram_no_cap_no_note(mock_pg, mock_load, mock_bridge, mock_tg):
    """When total == selected, no cap note appears in Telegram message."""
    mock_load.return_value = (
        [{"id": 1, "symbol": "RKLB", "strategy": "small-cap", "score": 0.75,
          "fundamentals": 0.8, "news_sentiment": 0.7, "sector_momentum": 0.6,
          "technicals": 0.5, "risk": 0.4, "rationale": "ok", "raw_inputs": {}}],
        1,
    )
    mock_bridge.return_value = {
        "decision": "BUY", "score": 0.80, "confidence": "HIGH",
        "vs_gemma4": "agrees", "key_concern": "none", "rationale": "strong",
    }
    mock_conn = MagicMock()
    mock_pg.connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_pg.connect.return_value.__exit__ = MagicMock(return_value=False)

    from scripts.claude_second_pass import main
    main()

    mock_tg.assert_called_once()
    msg = mock_tg.call_args[0][0]
    assert "cap" not in msg.lower()

"""Tests for scripts.fill_outcomes — track price moves after scored symbols."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from scripts.fill_outcomes import (
    OFFSETS,
    QUERY_SQL,
    UPSERT_SQL,
    _close_price,
    _return,
    fill_outcomes,
)


TODAY = date(2025, 6, 15)


def _make_research_row(
    run_id: int,
    symbol: str,
    run_date: date,
    price_at_decision: float | None = None,
    mt5_name: str | None = None,
):
    """Return a tuple matching the 5-column SELECT: id, symbol, run_date, price_at_decision, mt5_name."""
    return (run_id, symbol, run_date, price_at_decision, mt5_name)


def _price_df(close: float, dt: date) -> pd.DataFrame:
    """Build a single-row DataFrame mimicking yfinance output."""
    idx = pd.DatetimeIndex([pd.Timestamp(dt)])
    return pd.DataFrame({"Close": [close]}, index=idx)


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["Close"])


# ---------------------------------------------------------------------------
# SQL shape tests
# ---------------------------------------------------------------------------

class TestQuerySqlShape:
    def test_query_uses_any_not_in(self):
        assert "run_date = ANY" in QUERY_SQL
        assert "decision = 'BUY'" not in QUERY_SQL

    def test_query_selects_five_columns(self):
        assert "r.id" in QUERY_SQL
        assert "r.symbol" in QUERY_SQL
        assert "r.run_date" in QUERY_SQL
        assert "r.price_at_decision" in QUERY_SQL
        assert "u.mt5_name" in QUERY_SQL

    def test_upsert_has_on_conflict(self):
        assert "INSERT INTO cfd_outcomes" in UPSERT_SQL
        assert "ON CONFLICT (research_run_id) DO UPDATE" in UPSERT_SQL

    def test_offsets_are_1_5_10_30_60_90(self):
        assert OFFSETS == [1, 5, 10, 30, 60, 90]


# ---------------------------------------------------------------------------
# _return helper
# ---------------------------------------------------------------------------

class TestReturnHelper:
    def test_normal_return(self):
        assert _return(100.0, 115.0) == pytest.approx(0.15)

    def test_none_price_at_call(self):
        assert _return(None, 115.0) is None

    def test_none_price_nd(self):
        assert _return(100.0, None) is None

    def test_zero_price_at_call(self):
        assert _return(0.0, 115.0) is None


# ---------------------------------------------------------------------------
# _close_price dual-source fallback
# ---------------------------------------------------------------------------

class TestClosePriceFallback:
    @patch("scripts.fill_outcomes._yf_close")
    @patch("scripts.fill_outcomes._mt5_close")
    def test_mt5_primary_used_when_available(self, mock_mt5, mock_yf):
        mock_mt5.return_value = 42.0
        result = _close_price("AAPL", "AAPL.r", date(2025, 5, 1))
        assert result == 42.0
        mock_yf.assert_not_called()

    @patch("scripts.fill_outcomes._yf_close")
    @patch("scripts.fill_outcomes._mt5_close")
    def test_yf_fallback_when_mt5_returns_none(self, mock_mt5, mock_yf):
        mock_mt5.return_value = None
        mock_yf.return_value = 99.5
        result = _close_price("AAPL", "AAPL.r", date(2025, 5, 1))
        assert result == 99.5

    @patch("scripts.fill_outcomes._yf_close")
    @patch("scripts.fill_outcomes._mt5_close")
    def test_none_when_both_fail(self, mock_mt5, mock_yf):
        mock_mt5.return_value = None
        mock_yf.return_value = None
        result = _close_price("AAPL", "AAPL.r", date(2025, 5, 1))
        assert result is None

    @patch("scripts.fill_outcomes._yf_close")
    @patch("scripts.fill_outcomes._mt5_close")
    def test_no_mt5_name_still_tries_mt5_with_empty_string(self, mock_mt5, mock_yf):
        mock_mt5.return_value = None
        mock_yf.return_value = 50.0
        result = _close_price("AAPL", None, date(2025, 5, 1))
        mock_mt5.assert_called_once_with("", date(2025, 5, 1))
        assert result == 50.0


# ---------------------------------------------------------------------------
# fill_outcomes integration tests
# ---------------------------------------------------------------------------

class TestFillOutcomes:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_empty_query_fills_zero(self, mock_cp, mock_date, mock_conn_factory, caplog):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        conn = mock_conn_factory([])
        with caplog.at_level(logging.INFO):
            count = fill_outcomes(conn)
        assert count == 0
        mock_cp.assert_not_called()
        assert "Filled 0 outcomes" in caplog.text

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_return_30d_calculation(self, mock_cp, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "AAPL", run_date, price_at_decision=100.0)
        conn = mock_conn_factory([row])

        def cp_side_effect(symbol, mt5_name, target_date):
            if target_date == run_date + timedelta(days=30):
                return 115.0
            return None

        mock_cp.side_effect = cp_side_effect
        fill_outcomes(conn)
        cursor = conn.cursor()
        upsert_call = cursor.execute.call_args_list[-1]
        params = upsert_call[0][1]
        assert params["price_at_call"] == 100.0
        assert params["price_30d"] == 115.0
        assert params["return_30d"] == pytest.approx(0.15)

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_fills_all_eligible_offsets(self, mock_cp, mock_date, mock_conn_factory):
        """A row 90 days old should have all 6 offsets filled."""
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=90)
        row = _make_research_row(1, "AAPL", run_date, price_at_decision=100.0)
        conn = mock_conn_factory([row])
        mock_cp.return_value = 110.0
        fill_outcomes(conn)
        params = conn.cursor().execute.call_args_list[-1][0][1]
        for d in OFFSETS:
            assert params[f"price_{d}d"] == 110.0
            assert params[f"return_{d}d"] is not None

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_only_eligible_offsets_filled(self, mock_cp, mock_date, mock_conn_factory):
        """A row only 5 days old should fill 1d and 5d but not 10/30/60/90."""
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=5)
        row = _make_research_row(1, "AAPL", run_date, price_at_decision=100.0)
        conn = mock_conn_factory([row])
        mock_cp.return_value = 105.0
        fill_outcomes(conn)
        params = conn.cursor().execute.call_args_list[-1][0][1]
        assert params["price_1d"] == 105.0
        assert params["price_5d"] == 105.0
        assert params["price_10d"] is None
        assert params["price_30d"] is None

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_delisted_symbol_yields_none_prices(self, mock_cp, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "DELIST", run_date)
        conn = mock_conn_factory([row])
        mock_cp.return_value = None
        fill_outcomes(conn)
        params = conn.cursor().execute.call_args_list[-1][0][1]
        assert params["price_at_call"] is None
        assert params["price_30d"] is None
        assert params["return_30d"] is None

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_stored_price_at_decision_used_as_price_at_call(self, mock_cp, mock_date, mock_conn_factory):
        """When price_at_decision is set in the DB row, _close_price is NOT called for it."""
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=1)
        row = _make_research_row(1, "AAPL", run_date, price_at_decision=150.0)
        conn = mock_conn_factory([row])
        mock_cp.return_value = 155.0
        fill_outcomes(conn)
        params = conn.cursor().execute.call_args_list[-1][0][1]
        # price_at_call should use the stored value, not _close_price result
        assert params["price_at_call"] == 150.0

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_missing_stored_price_fetches_retroactively(self, mock_cp, mock_date, mock_conn_factory):
        """When price_at_decision is None, _close_price is called for run_date."""
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=1)
        row = _make_research_row(1, "AAPL", run_date, price_at_decision=None)
        conn = mock_conn_factory([row])

        def cp_side_effect(symbol, mt5_name, target_date):
            if target_date == run_date:
                return 148.0
            return 150.0

        mock_cp.side_effect = cp_side_effect
        fill_outcomes(conn)
        params = conn.cursor().execute.call_args_list[-1][0][1]
        assert params["price_at_call"] == 148.0

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_logs_filled_count(self, mock_cp, mock_date, mock_conn_factory, caplog):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        rows = [
            _make_research_row(i, f"SYM{i}", TODAY - timedelta(days=30))
            for i in range(1, 4)
        ]
        conn = mock_conn_factory(rows)
        mock_cp.return_value = 100.0
        with caplog.at_level(logging.INFO):
            count = fill_outcomes(conn)
        assert count == 3
        assert "Filled 3 outcomes" in caplog.text

    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes._close_price")
    def test_idempotent_rerun_uses_upsert(self, mock_cp, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        row = _make_research_row(1, "AAPL", TODAY - timedelta(days=30), price_at_decision=100.0)
        conn = mock_conn_factory([row])
        mock_cp.return_value = 110.0
        fill_outcomes(conn)
        fill_outcomes(conn)
        for c in conn.cursor().execute.call_args_list:
            sql = c[0][0]
            if "INSERT INTO cfd_outcomes" in sql:
                assert "ON CONFLICT" in sql

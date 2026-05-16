"""Tests for scripts.fill_outcomes — fetch 30/60/90d prices for past BUY calls."""

from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import MagicMock, call, patch

import pandas as pd
import pytest

from scripts.fill_outcomes import fill_outcomes, _fetch_close_price


TODAY = date(2025, 6, 15)


def _make_research_row(
    run_id: int, symbol: str, run_date: date, price_at_call: float | None = None
):
    """Return a tuple matching the SELECT columns: id, symbol, run_date."""
    return (run_id, symbol, run_date)


def _price_df(close: float, dt: date) -> pd.DataFrame:
    """Build a single-row DataFrame mimicking yfinance output."""
    idx = pd.DatetimeIndex([pd.Timestamp(dt)])
    return pd.DataFrame({"Close": [close]}, index=idx)


def _empty_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["Close"])


class TestFillOutcomesQueriesBuyDecisionsAt30_60_90dOffsets:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_query_filters_correct_dates(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        conn = mock_conn_factory([])
        fill_outcomes(conn)
        sql = conn.cursor().execute.call_args_list[0][0][0]
        assert "decision = 'BUY'" in sql
        assert "run_date IN" in sql


class TestFillOutcomesComputesReturnPct:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_return_30d_calculation(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "AAPL", run_date)
        conn = mock_conn_factory([row])

        def download_side_effect(symbol, start, end, progress=False):
            start_date = start if isinstance(start, date) else start.date()
            if start_date == run_date:
                return _price_df(100.0, run_date)
            elif start_date == TODAY:
                return _price_df(115.0, TODAY)
            return _empty_df()

        mock_yf.download.side_effect = download_side_effect
        fill_outcomes(conn)
        cursor = conn.cursor()
        upsert_call = cursor.execute.call_args_list[-1]
        params = upsert_call[0][1]
        assert params["return_30d"] == pytest.approx(0.15)


class TestFillOutcomesDelistedSymbolYieldsNonePrices:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_delisted_returns_none(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "DELIST", run_date)
        conn = mock_conn_factory([row])
        mock_yf.download.return_value = _empty_df()
        fill_outcomes(conn)
        cursor = conn.cursor()
        upsert_call = cursor.execute.call_args_list[-1]
        params = upsert_call[0][1]
        assert params["price_at_call"] is None
        assert params["price_30d"] is None
        assert params["return_30d"] is None


class TestFillOutcomesUpsertsWithOnConflict:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_upsert_sql_contains_on_conflict(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "AAPL", run_date)
        conn = mock_conn_factory([row])
        mock_yf.download.return_value = _price_df(100.0, run_date)
        fill_outcomes(conn)
        cursor = conn.cursor()
        upsert_call = cursor.execute.call_args_list[-1]
        sql = upsert_call[0][0]
        assert "INSERT INTO cfd_outcomes" in sql
        assert "ON CONFLICT (research_run_id) DO UPDATE" in sql


class TestFillOutcomesIdempotentRerunNoDuplicates:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_two_runs_use_upsert(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "AAPL", run_date)
        conn = mock_conn_factory([row])
        mock_yf.download.return_value = _price_df(100.0, run_date)
        fill_outcomes(conn)
        fill_outcomes(conn)
        # Both calls use upsert (ON CONFLICT), not plain INSERT
        for c in conn.cursor().execute.call_args_list:
            sql = c[0][0]
            if "INSERT INTO cfd_outcomes" in sql:
                assert "ON CONFLICT" in sql


class TestFillOutcomesPrintsFilledCount:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_prints_count(self, mock_yf, mock_date, mock_conn_factory, capsys):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        rows = [
            _make_research_row(i, f"SYM{i}", TODAY - timedelta(days=30))
            for i in range(1, 4)
        ]
        conn = mock_conn_factory(rows)
        mock_yf.download.return_value = _price_df(100.0, TODAY - timedelta(days=30))
        fill_outcomes(conn)
        captured = capsys.readouterr()
        assert "Filled 3 outcomes" in captured.out


class TestFillOutcomesEmptyQueryResultFillsZero:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_no_rows_no_downloads(self, mock_yf, mock_date, mock_conn_factory, capsys):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        conn = mock_conn_factory([])
        fill_outcomes(conn)
        mock_yf.download.assert_not_called()
        captured = capsys.readouterr()
        assert "Filled 0 outcomes" in captured.out


class TestFillOutcomesFetchesPriceAtCallViaYfinance:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_fetches_price_at_call(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=30)
        row = _make_research_row(1, "AAPL", run_date)
        conn = mock_conn_factory([row])

        def download_side_effect(symbol, start, end, progress=False):
            start_date = start if isinstance(start, date) else start.date()
            if start_date == run_date:
                return _price_df(100.0, run_date)
            return _price_df(110.0, TODAY)

        mock_yf.download.side_effect = download_side_effect
        fill_outcomes(conn)
        # Verify yfinance was called with run_date to get price_at_call
        calls = mock_yf.download.call_args_list
        run_date_calls = [
            c for c in calls
            if c[1].get("start", c[0][1] if len(c[0]) > 1 else None) == run_date
            or c.kwargs.get("start") == run_date
        ]
        assert len(run_date_calls) >= 1


class TestFillOutcomesFetchesClosePriceViaYfinance:
    @patch("scripts.fill_outcomes.date")
    @patch("scripts.fill_outcomes.yf")
    def test_fetches_outcome_prices(self, mock_yf, mock_date, mock_conn_factory):
        mock_date.today.return_value = TODAY
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        run_date = TODAY - timedelta(days=60)
        outcome_30d = run_date + timedelta(days=30)
        outcome_60d = run_date + timedelta(days=60)
        row = _make_research_row(1, "MSFT", run_date)
        conn = mock_conn_factory([row])

        def download_side_effect(symbol, start, end, progress=False):
            start_date = start if isinstance(start, date) else start.date()
            if start_date == run_date:
                return _price_df(200.0, run_date)
            elif start_date == outcome_30d:
                return _price_df(210.0, outcome_30d)
            elif start_date == outcome_60d:
                return _price_df(220.0, outcome_60d)
            return _empty_df()

        mock_yf.download.side_effect = download_side_effect
        fill_outcomes(conn)
        # Verify calls were made for outcome dates
        call_starts = [c.kwargs.get("start") for c in mock_yf.download.call_args_list]
        assert run_date in call_starts
        assert outcome_30d in call_starts
        assert outcome_60d in call_starts

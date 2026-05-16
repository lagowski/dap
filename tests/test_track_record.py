"""Tests for scripts.track_record — last 50 BUY calls with outcomes."""

from __future__ import annotations

from datetime import date

from scripts.track_record import TRACK_RECORD_SQL, compute_summary, get_track_record


def _make_row(symbol: str, run_date: date, score: float, r30: float, r60: float, r90: float):
    return (symbol, run_date, score, r30, r60, r90)


class TestGetTrackRecordReturnsLast50BuyCallsSortedDesc:
    def test_limits_to_50_rows(self, mock_conn_factory):
        rows = [
            _make_row(f"SYM{i}", date(2025, 1, 1), 80.0, 5.0, 10.0, 15.0)
            for i in range(60)
        ]
        conn = mock_conn_factory(rows)
        result = get_track_record(conn)
        # DB handles LIMIT 50, but if DB returns 60 we still get 60
        # The contract is the SQL has LIMIT 50 — verify SQL, not truncation
        assert len(result) == 60  # passes through what DB returns
        # Verify SQL has ORDER BY and LIMIT
        sql = conn.cursor().execute.call_args[0][0]
        assert "ORDER BY r.run_date DESC" in sql
        assert "LIMIT 50" in sql


class TestGetTrackRecordRowContainsAllOutcomeFields:
    def test_fields_present(self, mock_conn_factory):
        rows = [_make_row("AAPL", date(2025, 3, 1), 85.0, 3.0, 7.0, 12.0)]
        conn = mock_conn_factory(rows)
        result = get_track_record(conn)
        expected_keys = {"symbol", "run_date", "score", "return_30d", "return_60d", "return_90d", "is_win"}
        assert set(result[0].keys()) == expected_keys


class TestGetTrackRecordWinLossClassification:
    def test_positive_return_is_win(self, mock_conn_factory):
        rows = [_make_row("WIN", date(2025, 1, 1), 90.0, 5.0, 10.0, 15.0)]
        conn = mock_conn_factory(rows)
        assert get_track_record(conn)[0]["is_win"] is True

    def test_negative_return_is_loss(self, mock_conn_factory):
        rows = [_make_row("LOSE", date(2025, 1, 1), 40.0, -2.0, -5.0, -8.0)]
        conn = mock_conn_factory(rows)
        assert get_track_record(conn)[0]["is_win"] is False

    def test_zero_return_is_loss(self, mock_conn_factory):
        rows = [_make_row("FLAT", date(2025, 1, 1), 50.0, 0.0, 0.0, 0.0)]
        conn = mock_conn_factory(rows)
        assert get_track_record(conn)[0]["is_win"] is False


class TestGetTrackRecordSummaryStats:
    def test_computes_correct_stats(self):
        rows = [
            {"return_60d": 10.0, "is_win": True},
            {"return_60d": 8.0, "is_win": True},
            {"return_60d": -4.0, "is_win": False},
            {"return_60d": 12.0, "is_win": True},
            {"return_60d": 2.0, "is_win": True},
        ]
        summary = compute_summary(rows)
        assert summary["total"] == 5
        assert summary["win_rate"] == 80.0  # 4/5 * 100
        assert summary["avg_return_60d"] == 5.6  # (10+8-4+12+2)/5


class TestGetTrackRecordEmptyResultSet:
    def test_empty_rows(self, mock_conn_factory):
        conn = mock_conn_factory([])
        result = get_track_record(conn)
        assert result == []

    def test_empty_summary(self):
        summary = compute_summary([])
        assert summary == {"total": 0, "win_rate": 0.0, "avg_return_60d": 0.0}


class TestGetTrackRecordSqlQueriesBuyWithAllReturnColumns:
    def test_sql_correctness(self, mock_conn_factory):
        conn = mock_conn_factory([])
        get_track_record(conn)
        sql = conn.cursor().execute.call_args[0][0]
        assert "return_30d" in sql
        assert "return_60d" in sql
        assert "return_90d" in sql
        assert "decision = 'BUY'" in sql
        assert "ORDER BY r.run_date DESC" in sql
        assert "LIMIT 50" in sql

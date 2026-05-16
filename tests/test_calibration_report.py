"""Tests for scripts.calibration_report — win rate and avg return by sector/strategy."""

from __future__ import annotations

from unittest.mock import patch

from scripts.calibration_report import (
    CALIBRATION_SQL,
    format_report,
    generate_report,
    main,
)


# ── fixture rows: (symbol, strategy, sector, return_60d) ──


def _rows_mixed():
    """3 wins, 2 losses across two sectors and two strategies."""
    return [
        ("AAPL", "large-cap", "Technology", 15.0),
        ("MSFT", "large-cap", "Technology", 8.0),
        ("XOM", "small-cap", "Energy", -3.0),
        ("CVX", "small-cap", "Energy", 5.0),
        ("GOOG", "large-cap", "Technology", -2.0),
    ]


class TestGenerateReportQueriesBuyCallsWithFilled60d:
    def test_sql_contains_required_clauses(self, mock_conn_factory):
        conn = mock_conn_factory(_rows_mixed())
        generate_report(conn)
        sql = conn.cursor().execute.call_args[0][0]
        assert "decision = 'BUY'" in sql
        assert "return_60d IS NOT NULL" in sql
        assert "research_run_id" in sql

    def test_sql_constant_matches(self):
        assert "decision = 'BUY'" in CALIBRATION_SQL
        assert "return_60d IS NOT NULL" in CALIBRATION_SQL
        assert "research_run_id" in CALIBRATION_SQL


class TestGenerateReportReturnsTotalAndWinRate:
    def test_totals(self, mock_conn_factory):
        conn = mock_conn_factory(_rows_mixed())
        result = generate_report(conn)
        assert result["total"] == 5
        assert result["win_rate"] == 60.0  # 3/5
        expected_avg = round((15.0 + 8.0 - 3.0 + 5.0 - 2.0) / 5, 1)
        assert result["avg_return_60d"] == expected_avg


class TestGenerateReportAvgReturnBySector:
    def test_sector_breakdown(self, mock_conn_factory):
        conn = mock_conn_factory(_rows_mixed())
        result = generate_report(conn)
        sb = result["sector_breakdown"]
        assert sb["Technology"] == round((15.0 + 8.0 - 2.0) / 3, 1)
        assert sb["Energy"] == round((-3.0 + 5.0) / 2, 1)


class TestGenerateReportAvgReturnByStrategy:
    def test_strategy_breakdown(self, mock_conn_factory):
        conn = mock_conn_factory(_rows_mixed())
        result = generate_report(conn)
        stb = result["strategy_breakdown"]
        assert stb["large-cap"] == round((15.0 + 8.0 - 2.0) / 3, 1)
        assert stb["small-cap"] == round((-3.0 + 5.0) / 2, 1)


class TestGenerateReportNullSectorGroupedAsUnknown:
    def test_null_sector(self, mock_conn_factory):
        rows = [
            ("XYZ", "small-cap", None, 10.0),
            ("ABC", "large-cap", None, -4.0),
        ]
        conn = mock_conn_factory(rows)
        result = generate_report(conn)
        assert "Unknown" in result["sector_breakdown"]
        assert result["sector_breakdown"]["Unknown"] == round((10.0 - 4.0) / 2, 1)


class TestFormatReportContainsTargetSummary:
    def test_summary_sentence(self):
        data = {
            "total": 50,
            "wins": 30,
            "losses": 20,
            "win_rate": 60.0,
            "avg_return_60d": 12.3,
            "sector_breakdown": {},
            "strategy_breakdown": {},
        }
        md = format_report(data)
        assert (
            "Of my last 50 BUY calls, 30 are up, 20 are down. "
            "Average return at 60 days: +12.3%." in md
        )


class TestFormatReportContainsValidMarkdownTable:
    def test_markdown_tables(self):
        data = {
            "total": 2,
            "wins": 1,
            "losses": 1,
            "win_rate": 50.0,
            "avg_return_60d": 5.0,
            "sector_breakdown": {"Technology": 10.0},
            "strategy_breakdown": {"large-cap": 10.0},
        }
        md = format_report(data)
        assert "| Sector" in md
        assert "| Strategy" in md
        assert "| ---" in md
        assert "| Technology" in md
        assert "| large-cap" in md


class TestGenerateReportEmptyResultSet:
    def test_empty(self, mock_conn_factory):
        conn = mock_conn_factory([])
        result = generate_report(conn)
        assert result["total"] == 0
        assert result["win_rate"] == 0.0
        assert result["avg_return_60d"] == 0.0
        assert result["sector_breakdown"] == {}
        assert result["strategy_breakdown"] == {}


class TestMainPrintsMarkdownToStdout:
    def test_main_stdout(self, mock_conn_factory, capsys):
        conn = mock_conn_factory(_rows_mixed())
        with patch("scripts.calibration_report._get_connection", return_value=conn):
            main()
        captured = capsys.readouterr()
        assert "# Calibration Report" in captured.out
        assert "BUY calls" in captured.out

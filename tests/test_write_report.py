"""Tests for scripts.write_report — markdown generation + DB insert."""

from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock, patch

import pytest

from scripts.write_report import (
    derive_confidence,
    generate_report_md,
    insert_research_run,
    write_report,
)


# ---------------------------------------------------------------------------
# generate_report_md
# ---------------------------------------------------------------------------

def test_generate_report_md_contains_all_nine_sections(sample_upstream_outputs: dict) -> None:
    md = generate_report_md(sample_upstream_outputs)
    for header in [
        "## Summary",
        "## Score",
        "## Fundamentals",
        "## Technicals",
        "## News",
        "## Sector",
        "## Rationale",
        "## Key Risks",
        "## Key Catalysts",
    ]:
        assert header in md, f"Missing section: {header}"


# ---------------------------------------------------------------------------
# derive_confidence
# ---------------------------------------------------------------------------

def test_derive_confidence_high_when_score_above_075() -> None:
    assert derive_confidence(0.76) == "HIGH"


def test_derive_confidence_medium_at_boundary_075() -> None:
    assert derive_confidence(0.75) == "MEDIUM"


def test_derive_confidence_medium_at_boundary_060() -> None:
    assert derive_confidence(0.60) == "MEDIUM"


def test_derive_confidence_low_below_060() -> None:
    assert derive_confidence(0.59) == "LOW"


# ---------------------------------------------------------------------------
# insert_research_run
# ---------------------------------------------------------------------------

@patch("scripts.write_report.psycopg.connect")
def test_insert_research_run_calls_db_with_all_15_columns(
    mock_connect: MagicMock,
    sample_upstream_outputs: dict,
) -> None:
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    run_id = "test-run-id"
    report_md = "# Report"
    confidence = "MEDIUM"

    insert_research_run(
        data=sample_upstream_outputs,
        run_id=run_id,
        report_md=report_md,
        confidence=confidence,
    )

    mock_cursor.execute.assert_called_once()
    sql = mock_cursor.execute.call_args[0][0]
    params = mock_cursor.execute.call_args[0][1]

    expected_columns = [
        "symbol",
        "run_date",
        "strategy",
        "score",
        "decision",
        "confidence",
        "fundamentals",
        "news_sentiment",
        "sector_momentum",
        "technicals",
        "risk",
        "rationale",
        "raw_inputs",
        "report_md",
        "dap_run_id",
    ]
    for col in expected_columns:
        assert col in sql, f"Missing column in INSERT: {col}"

    # Params must be a tuple (parameterised query, not f-string)
    assert isinstance(params, tuple)


# ---------------------------------------------------------------------------
# write_report (orchestrator)
# ---------------------------------------------------------------------------

@patch("scripts.write_report.psycopg.connect")
def test_write_report_returns_run_id_report_md_decision(
    mock_connect: MagicMock,
    sample_upstream_outputs: dict,
) -> None:
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    result = write_report(sample_upstream_outputs)
    assert set(result.keys()) == {"run_id", "report_md", "decision"}


@patch("scripts.write_report.psycopg.connect")
def test_write_report_uses_dap_run_id_from_context(
    mock_connect: MagicMock,
    sample_upstream_outputs: dict,
) -> None:
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    dap_id = "dap-abc-123"
    sample_upstream_outputs["dap_run_id"] = dap_id

    result = write_report(sample_upstream_outputs)
    assert result["run_id"] == dap_id

    params = mock_cursor.execute.call_args[0][1]
    assert dap_id in params


@patch("scripts.write_report.psycopg.connect")
def test_write_report_generates_uuid_when_no_dap_run_id(
    mock_connect: MagicMock,
    sample_upstream_outputs: dict,
) -> None:
    mock_conn = MagicMock()
    mock_cursor = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=mock_conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    mock_conn.cursor.return_value.__enter__ = MagicMock(return_value=mock_cursor)
    mock_conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    sample_upstream_outputs.pop("dap_run_id", None)

    result = write_report(sample_upstream_outputs)
    # Should be a valid UUID
    uuid.UUID(result["run_id"])

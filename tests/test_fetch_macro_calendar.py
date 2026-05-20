"""Tests for scripts/fetch_macro_calendar.py — macro calendar fetcher."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from scripts.fetch_macro_calendar import fetch_macro_calendar, _parse_calendar_html, _parse_impact


# ---------------------------------------------------------------------------
# Sample HTML
# ---------------------------------------------------------------------------

SAMPLE_CALENDAR_HTML = """
<html><body>
<table>
  <tr class="calendar__row">
    <td class="calendar__date"><span>May 20</span></td>
    <td class="calendar__event"><span>FOMC Meeting Minutes</span></td>
    <td class="calendar__impact"><span class="high"></span></td>
  </tr>
  <tr class="calendar__row">
    <td class="calendar__date"><span></span></td>
    <td class="calendar__event"><span>CPI m/m</span></td>
    <td class="calendar__impact"><span class="medium"></span></td>
  </tr>
  <tr class="calendar__row">
    <td class="calendar__date"><span>May 21</span></td>
    <td class="calendar__event"><span>Existing Home Sales</span></td>
    <td class="calendar__impact"><span class="low"></span></td>
  </tr>
</table>
</body></html>
"""


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------


def test_parse_calendar_html_returns_event_dicts():
    result = _parse_calendar_html(SAMPLE_CALENDAR_HTML)
    assert isinstance(result, list)
    assert len(result) == 3
    for item in result:
        assert set(item.keys()) == {"event", "date", "impact"}


def test_parse_calendar_html_impact_values_valid():
    result = _parse_calendar_html(SAMPLE_CALENDAR_HTML)
    valid_impacts = {"high", "medium", "low"}
    for item in result:
        assert item["impact"] in valid_impacts


def test_parse_calendar_html_date_propagates():
    result = _parse_calendar_html(SAMPLE_CALENDAR_HTML)
    assert result[0]["date"] == "May 20"
    assert result[1]["date"] == "May 20"  # inherits from previous row
    assert result[2]["date"] == "May 21"


# ---------------------------------------------------------------------------
# HTTP integration (mocked)
# ---------------------------------------------------------------------------


@patch("scripts.fetch_macro_calendar.httpx.get")
def test_fetch_macro_calendar_returns_event_dicts(mock_get):
    resp = MagicMock()
    resp.status_code = 200
    resp.text = SAMPLE_CALENDAR_HTML
    resp.raise_for_status = MagicMock()
    mock_get.return_value = resp

    result = fetch_macro_calendar()
    assert isinstance(result, list)
    assert len(result) == 3
    for item in result:
        assert set(item.keys()) == {"event", "date", "impact"}


@patch("scripts.fetch_macro_calendar.httpx.get")
def test_fetch_macro_calendar_impact_values_valid(mock_get):
    resp = MagicMock()
    resp.status_code = 200
    resp.text = SAMPLE_CALENDAR_HTML
    resp.raise_for_status = MagicMock()
    mock_get.return_value = resp

    result = fetch_macro_calendar()
    valid_impacts = {"high", "medium", "low"}
    for item in result:
        assert item["impact"] in valid_impacts


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------


@patch("scripts.fetch_macro_calendar.httpx.get")
def test_fetch_macro_calendar_network_error_returns_empty(mock_get):
    mock_get.side_effect = Exception("Connection refused")
    result = fetch_macro_calendar()
    assert result == []


# ---------------------------------------------------------------------------
# Impact parser
# ---------------------------------------------------------------------------


def test_parse_impact_high():
    cell = MagicMock()
    cell.get.return_value = ["high"]
    assert _parse_impact(cell) == "high"


def test_parse_impact_none():
    assert _parse_impact(None) == "low"


# ---------------------------------------------------------------------------
# JSON serialisable
# ---------------------------------------------------------------------------


@patch("scripts.fetch_macro_calendar.httpx.get")
def test_output_is_json_serializable(mock_get):
    resp = MagicMock()
    resp.status_code = 200
    resp.text = SAMPLE_CALENDAR_HTML
    resp.raise_for_status = MagicMock()
    mock_get.return_value = resp

    result = fetch_macro_calendar()
    serialized = json.dumps(result)
    assert isinstance(serialized, str)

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

SAMPLE_EVENTS = [
    {"event": "FOMC Meeting Minutes", "date": "May 20", "impact": "high"},
    {"event": "CPI m/m", "date": "May 20", "impact": "medium"},
    {"event": "Existing Home Sales", "date": "May 21", "impact": "low"},
]


# ---------------------------------------------------------------------------
# Schema tests (_parse_calendar_html is pure — no mocks needed)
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
# Playwright integration (mocked at function level)
# ---------------------------------------------------------------------------


@patch("scripts.fetch_macro_calendar._fetch_via_fred", return_value=[])
@patch("scripts.fetch_macro_calendar._fetch_via_playwright", return_value=SAMPLE_EVENTS)
def test_fetch_macro_calendar_playwright_returns_events(mock_pw, mock_fred):
    """When Playwright succeeds, its events are returned."""
    result = fetch_macro_calendar()
    assert isinstance(result, list)
    assert len(result) == 3
    for item in result:
        assert set(item.keys()) == {"event", "date", "impact"}


@patch("scripts.fetch_macro_calendar._fetch_via_fred", return_value=[])
@patch("scripts.fetch_macro_calendar._fetch_via_playwright", return_value=SAMPLE_EVENTS)
def test_fetch_macro_calendar_playwright_impact_valid(mock_pw, mock_fred):
    result = fetch_macro_calendar()
    valid_impacts = {"high", "medium", "low"}
    for item in result:
        assert item["impact"] in valid_impacts


# ---------------------------------------------------------------------------
# Error handling — Playwright fails, FRED fallback
# ---------------------------------------------------------------------------


@patch("scripts.fetch_macro_calendar._fetch_via_fred", return_value=[])
@patch("scripts.fetch_macro_calendar._fetch_via_playwright", return_value=[])
def test_fetch_macro_calendar_all_fail_returns_empty(mock_pw, mock_fred):
    result = fetch_macro_calendar()
    assert result == []


@patch("scripts.fetch_macro_calendar._fetch_via_fred", return_value=[
    {"event": "FOMC Rate Decision", "date": "2026-05-20", "impact": "high"},
])
@patch("scripts.fetch_macro_calendar._fetch_via_playwright", return_value=[])
def test_fetch_macro_calendar_falls_back_to_fred(mock_pw, mock_fred):
    """When Playwright fails, FRED fallback provides events."""
    result = fetch_macro_calendar()
    assert len(result) == 1
    assert result[0]["event"] == "FOMC Rate Decision"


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


def test_output_is_json_serializable():
    result = _parse_calendar_html(SAMPLE_CALENDAR_HTML)
    serialized = json.dumps(result)
    assert isinstance(serialized, str)

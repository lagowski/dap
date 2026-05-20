"""Fetch upcoming macro-economic calendar events (FOMC, CPI, NFP, etc.)."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

import httpx
from bs4 import BeautifulSoup

CALENDAR_URL = "https://www.forexfactory.com/calendar"


def fetch_macro_calendar() -> list[dict[str, Any]]:
    """Fetch upcoming macro events from Forex Factory calendar.

    Returns a list of dicts with keys: event, date, impact.
    Impact is one of: high, medium, low.
    """
    try:
        resp = httpx.get(
            CALENDAR_URL,
            headers={"User-Agent": "Mozilla/5.0 (compatible; CFD-Research/1.0)"},
            timeout=10.0,
            follow_redirects=True,
        )
        resp.raise_for_status()
    except Exception:
        return []

    return _parse_calendar_html(resp.text)


def _parse_calendar_html(html: str) -> list[dict[str, Any]]:
    """Parse Forex Factory calendar HTML into event dicts."""
    soup = BeautifulSoup(html, "lxml")
    events: list[dict[str, Any]] = []
    current_date = ""

    rows = soup.select("tr.calendar__row")
    for row in rows:
        date_cell = row.select_one("td.calendar__date span")
        if date_cell and date_cell.get_text(strip=True):
            current_date = date_cell.get_text(strip=True)

        event_cell = row.select_one("td.calendar__event span")
        impact_cell = row.select_one("td.calendar__impact span")

        if not event_cell:
            continue

        event_name = event_cell.get_text(strip=True)
        if not event_name:
            continue

        impact = _parse_impact(impact_cell)
        events.append({
            "event": event_name,
            "date": current_date,
            "impact": impact,
        })

    return events[:15]


def _parse_impact(cell) -> str:
    """Extract impact level from the impact cell."""
    if cell is None:
        return "low"
    classes = cell.get("class", [])
    class_str = " ".join(classes).lower()
    if "high" in class_str or "red" in class_str:
        return "high"
    if "medium" in class_str or "ora" in class_str or "yellow" in class_str:
        return "medium"
    return "low"


def parse_args(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Fetch macro-economic calendar events")
    parser.parse_args(argv)


def main() -> list[dict[str, Any]]:
    parse_args()
    return fetch_macro_calendar()


if __name__ == "__main__":
    try:
        result = main()
        print(json.dumps(result, indent=2))
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

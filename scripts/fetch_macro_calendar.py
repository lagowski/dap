"""Fetch upcoming macro-economic calendar events (FOMC, CPI, NFP, etc.)."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from bs4 import BeautifulSoup

CALENDAR_URL = "https://www.forexfactory.com/calendar"


def fetch_macro_calendar() -> list[dict[str, Any]]:
    """Fetch upcoming macro events from Forex Factory calendar.

    Uses Playwright headless browser to bypass Cloudflare JS challenges.
    Falls back to FRED API for key events if Playwright fetch fails.

    Returns a list of dicts with keys: event, date, impact.
    Impact is one of: high, medium, low.
    """
    events = _fetch_via_playwright()
    if not events:
        events = _fetch_via_fred()
    return events


def _fetch_via_playwright() -> list[dict[str, Any]]:
    """Fetch Forex Factory calendar using Playwright headless Chromium."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return []

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto(CALENDAR_URL, wait_until="networkidle", timeout=30_000)
            html = page.content()
            browser.close()
    except Exception:
        return []

    return _parse_calendar_html(html)


def _fetch_via_fred() -> list[dict[str, Any]]:
    """Fallback: fetch key macro release dates from FRED API."""
    api_key = os.getenv("FRED_API_KEY")
    if not api_key:
        return []

    try:
        from fredapi import Fred
    except ImportError:
        return []

    try:
        fred = Fred(api_key=api_key)
        # Key macro series: FOMC (FEDFUNDS), CPI (CPIAUCSL), NFP (PAYEMS)
        events: list[dict[str, Any]] = []
        series_map = {
            "FEDFUNDS": ("FOMC Rate Decision", "high"),
            "CPIAUCSL": ("CPI Release", "high"),
            "PAYEMS": ("Non-Farm Payrolls", "high"),
        }
        for series_id, (event_name, impact) in series_map.items():
            info = fred.get_series_latest_release(series_id)
            if info is not None and hasattr(info, "index") and len(info) > 0:
                last_date = str(info.index[-1].date())
                events.append({
                    "event": event_name,
                    "date": last_date,
                    "impact": impact,
                })
        return events
    except Exception:
        return []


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

"""Fetch classified macro/geopolitical signals from market_events for CFD risk scoring.

Unlike fetch_news_sentiment (which searches for ticker mentions), this module
aggregates HIGH/CRITICAL events that affect equity asset classes broadly — giving
the LLM real-time macro risk context it cannot derive from company-level news alone.

Returns a structured macro_signal dict injected into raw_inputs["market_signal"].
"""
from __future__ import annotations

import argparse
import json
import logging
import os
from typing import Any

import psycopg
from dotenv import load_dotenv

load_dotenv()
logger = logging.getLogger(__name__)

WINDOW_DAYS   = int(os.getenv("MARKET_EVENTS_WINDOW_DAYS", "7"))
MIN_RELEVANCE = os.getenv("MARKET_EVENTS_MIN_RELEVANCE", "MEDIUM")  # MEDIUM or HIGH

_DIRECTION_SCORE = {"BEARISH": -1.0, "BULLISH": 1.0, "MIXED": 0.0, "NEUTRAL": 0.0}
_RELEVANCE_RANK  = {"CRITICAL": 3, "HIGH": 2, "MEDIUM": 1, "LOW": 0}

# Regions relevant for EU/UK symbols
_EU_REGIONS = {"EU", "EUROPE", "EAST_EUROPE", "UK", "EUROZONE"}
# Regions relevant for US symbols
_US_REGIONS = {"US", "USA", "NORTH_AMERICA"}


def fetch_market_events(
    window_days: int = WINDOW_DAYS,
    database_url: str | None = None,
) -> dict[str, Any]:
    """Return aggregated macro signal from recent HIGH/CRITICAL equity events.

    Pulls events where asset_classes contains 'equities', relevance >= MIN_RELEVANCE,
    and event_date is within window_days. Computes a confidence-weighted net direction
    score and returns a structured dict for TOON encoding.
    """
    dsn = database_url or os.getenv("DATABASE_URL", "")
    if not dsn:
        return _empty()

    min_rank = _RELEVANCE_RANK.get(MIN_RELEVANCE, 1)
    relevance_filter = [k for k, v in _RELEVANCE_RANK.items() if v >= min_rank]

    try:
        with psycopg.connect(dsn) as conn:
            with conn.cursor(row_factory=psycopg.rows.dict_row) as cur:
                cur.execute(
                    """SELECT title, relevance, market_direction, confidence,
                              asset_classes, affected_regions, topic, tags
                       FROM market_events
                       WHERE event_date >= CURRENT_DATE - (%s || ' days')::INTERVAL
                         AND relevance = ANY(%s)
                         AND confidence >= 0.60
                         AND asset_classes @> '["equities"]'::jsonb
                       ORDER BY
                           CASE relevance
                               WHEN 'CRITICAL' THEN 4
                               WHEN 'HIGH'     THEN 3
                               WHEN 'MEDIUM'   THEN 2
                               ELSE 1
                           END DESC,
                           confidence DESC
                       LIMIT 20""",
                    (str(window_days), relevance_filter),
                )
                rows = cur.fetchall()
    except Exception as exc:
        logger.warning("fetch_market_events DB query failed: %s", exc)
        return _empty()

    if not rows:
        return _empty()

    # Aggregate
    weighted_dir   = 0.0
    weight_total   = 0.0
    critical_count = 0
    bearish_count  = 0
    bullish_count  = 0
    eu_impacted    = False
    us_impacted    = False
    key_events: list[str] = []
    regions_seen: set[str] = set()

    for row in rows:
        direction  = row["market_direction"] or "NEUTRAL"
        confidence = float(row["confidence"] or 0.5)
        relevance  = row["relevance"] or "MEDIUM"
        dir_score  = _DIRECTION_SCORE.get(direction, 0.0)

        # Upweight CRITICAL events
        weight = confidence * (1.5 if relevance == "CRITICAL" else 1.0)
        weighted_dir += dir_score * weight
        weight_total += weight

        if relevance == "CRITICAL":
            critical_count += 1
        if direction == "BEARISH":
            bearish_count += 1
        elif direction == "BULLISH":
            bullish_count += 1

        regions = set(row["affected_regions"] or [])
        regions_seen |= regions
        if regions & _EU_REGIONS:
            eu_impacted = True
        if regions & _US_REGIONS:
            us_impacted = True

        if len(key_events) < 3:
            key_events.append(row["title"])

    net_direction = round(weighted_dir / weight_total, 3) if weight_total > 0 else 0.0

    # Macro risk level
    if critical_count >= 1 or (bearish_count >= 3 and net_direction <= -0.4):
        macro_risk = "HIGH"
    elif bearish_count >= 2 or abs(net_direction) >= 0.2:
        macro_risk = "MEDIUM"
    else:
        macro_risk = "LOW"

    return {
        "macro_risk":       macro_risk,
        "net_direction":    net_direction,
        "critical_count":   critical_count,
        "bearish_count":    bearish_count,
        "bullish_count":    bullish_count,
        "total_events":     len(rows),
        "eu_impacted":      eu_impacted,
        "us_impacted":      us_impacted,
        "key_events":       key_events,
        "regions_affected": sorted(regions_seen),
        "window_days":      window_days,
    }


def _empty() -> dict[str, Any]:
    return {
        "macro_risk": "LOW", "net_direction": 0.0,
        "critical_count": 0, "bearish_count": 0, "bullish_count": 0,
        "total_events": 0, "eu_impacted": False, "us_impacted": False,
        "key_events": [], "regions_affected": [], "window_days": WINDOW_DAYS,
    }


if __name__ == "__main__":
    import logging
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=WINDOW_DAYS)
    args = parser.parse_args()
    print(json.dumps(fetch_market_events(window_days=args.days), indent=2))

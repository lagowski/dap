"""Tests for scripts/fetch_analyst_actions.py — Finviz analyst actions scraper."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from scripts.fetch_analyst_actions import fetch_analyst_actions, _normalize_action


# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

SAMPLE_RATINGS_DF = pd.DataFrame([
    {"Date": "2026-05-15", "Status": "Upgrade", "Outer": "Goldman Sachs",
     "Rating": "Buy", "Price": "$15.00"},
    {"Date": "2026-05-14", "Status": "Downgrade", "Outer": "Morgan Stanley",
     "Rating": "Sell", "Price": "$8.00"},
    {"Date": "2026-05-13", "Status": "Reiterated", "Outer": "JPMorgan",
     "Rating": "Hold", "Price": "$12.00"},
])


# ---------------------------------------------------------------------------
# Schema tests
# ---------------------------------------------------------------------------


@patch("scripts.fetch_analyst_actions.finvizfinance")
def test_fetch_analyst_actions_returns_required_fields(mock_fvf):
    instance = MagicMock()
    instance.ticker_outer_ratings.return_value = SAMPLE_RATINGS_DF
    mock_fvf.return_value = instance

    result = fetch_analyst_actions("SOFI")
    assert isinstance(result, list)
    assert len(result) == 3
    for item in result:
        assert set(item.keys()) == {"firm", "action", "rating", "price_target", "date"}


@patch("scripts.fetch_analyst_actions.finvizfinance")
def test_fetch_analyst_actions_action_values_are_valid(mock_fvf):
    instance = MagicMock()
    instance.ticker_outer_ratings.return_value = SAMPLE_RATINGS_DF
    mock_fvf.return_value = instance

    result = fetch_analyst_actions("SOFI")
    valid_actions = {"Upgrade", "Downgrade", "Reiterated"}
    for item in result:
        assert item["action"] in valid_actions


# ---------------------------------------------------------------------------
# Empty / error cases
# ---------------------------------------------------------------------------


@patch("scripts.fetch_analyst_actions.finvizfinance")
def test_fetch_analyst_actions_empty_for_unknown_symbol(mock_fvf):
    instance = MagicMock()
    instance.ticker_outer_ratings.side_effect = Exception("No data")
    mock_fvf.return_value = instance

    result = fetch_analyst_actions("ZZZZZ")
    assert result == []


@patch("scripts.fetch_analyst_actions.finvizfinance")
def test_fetch_analyst_actions_empty_dataframe_returns_empty_list(mock_fvf):
    instance = MagicMock()
    instance.ticker_outer_ratings.return_value = pd.DataFrame()
    mock_fvf.return_value = instance

    result = fetch_analyst_actions("SOFI")
    assert result == []


# ---------------------------------------------------------------------------
# Normalize action
# ---------------------------------------------------------------------------


def test_normalize_action_upgrade():
    assert _normalize_action("Upgrade") == "Upgrade"


def test_normalize_action_downgrade():
    assert _normalize_action("Downgrade") == "Downgrade"


def test_normalize_action_reiterated():
    assert _normalize_action("Reiterated") == "Reiterated"


def test_normalize_action_initiated():
    assert _normalize_action("Initiated") == "Reiterated"


def test_normalize_action_maintained():
    assert _normalize_action("Maintained") == "Reiterated"


# ---------------------------------------------------------------------------
# JSON serialisable
# ---------------------------------------------------------------------------


@patch("scripts.fetch_analyst_actions.finvizfinance")
def test_output_is_json_serializable(mock_fvf):
    instance = MagicMock()
    instance.ticker_outer_ratings.return_value = SAMPLE_RATINGS_DF
    mock_fvf.return_value = instance

    result = fetch_analyst_actions("SOFI")
    serialized = json.dumps(result)
    assert isinstance(serialized, str)

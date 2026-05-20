"""Shared test fixtures for CFD tests."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

# Pre-import scripts submodules so patch("scripts.X.fn") resolves correctly.
# This runs before any test collection so mock.patch can find the attributes.
_scripts_pkg = importlib.import_module("scripts")
for _sub in ("fetch_fundamentals", "fetch_news", "fetch_sector", "fetch_technicals",
             "fetch_news_sentiment", "fill_outcomes",
             "fetch_yahoo_news", "fetch_analyst_actions", "fetch_macro_calendar"):
    _full = f"scripts.{_sub}"
    if _full not in sys.modules:
        try:
            _mod = importlib.import_module(f".{_sub}", package="scripts")
            sys.modules[_full] = _mod
            setattr(_scripts_pkg, _sub, _mod)
        except ImportError:
            pass
    elif not hasattr(_scripts_pkg, _sub):
        setattr(_scripts_pkg, _sub, sys.modules[_full])

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def mock_conn_factory():
    """Return a factory that creates a mock DB connection with preset rows."""

    def _make(rows: list[tuple]) -> MagicMock:
        conn = MagicMock()
        cursor = MagicMock()
        cursor.fetchall.return_value = rows
        conn.cursor.return_value = cursor
        return conn

    return _make


@pytest.fixture()
def sample_upstream_outputs() -> dict:
    """Full upstream payload mimicking merged node outputs."""
    return {
        "symbol": "SOFI",
        "strategy": "momentum",
        "score": 0.72,
        "decision": "BUY",
        "rationale": "Strong technicals with improving fundamentals.",
        "fundamentals": {
            "pe_ratio": 25.3,
            "revenue_growth": 0.34,
            "score": 0.68,
        },
        "technicals": {
            "rsi": 58.2,
            "macd_signal": "bullish",
            "score": 0.75,
        },
        "news": {
            "sentiment": 0.6,
            "headline_count": 12,
            "score": 0.65,
        },
        "sector": {
            "relative_strength": 1.12,
            "sector_name": "Financials",
            "score": 0.70,
        },
        "risk": {
            "max_drawdown": -0.15,
            "volatility": 0.32,
            "score": 0.78,
        },
        "key_risks": [
            "High valuation relative to peers",
            "Regulatory headwinds in fintech sector",
        ],
        "key_catalysts": [
            "Bank charter driving margin expansion",
            "Accelerating member growth",
        ],
    }


@pytest.fixture()
def load_yaml():
    """Return a helper that loads and parses a YAML file relative to repo root."""

    def _load(rel_path: str) -> dict:
        return yaml.safe_load((REPO_ROOT / rel_path).read_text())

    return _load


@pytest.fixture()
def bundle_path():
    """Path to the cfd-research pipeline bundle JSON."""
    from pathlib import Path
    return (
        Path(__file__).resolve().parent.parent
        / "packages" / "cfd" / "pipelines" / "cfd-research.pipeline-bundle.json"
    )


@pytest.fixture()
def bundle(bundle_path):
    """Parsed cfd-research pipeline bundle."""
    import json
    return json.loads(bundle_path.read_text())

"""Integration tests for scripts/test_full_fetch.py smoke-test script."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from scripts.test_full_fetch import run_full_fetch


# --- Mock return values ---

MOCK_FUNDAMENTALS = {
    "symbol": "SOFI",
    "price": 12.50,
    "market_cap": 13_000_000_000,
    "pe_ratio": 25.3,
    "revenue_growth_yoy": 0.34,
    "debt_equity": 1.2,
    "float_shares": 900_000_000,
    "sector": "Financial Services",
    "industry": "Credit Services",
}

MOCK_TECHNICALS = {
    "symbol": "SOFI",
    "rsi_14": 58.2,
    "macd_signal": -0.05,
    "price_vs_50sma": 3.5,
    "price_vs_200sma": 12.1,
}

MOCK_NEWS = [
    {"headline": f"Headline {i}", "source": "Reuters", "datetime_utc": "2026-05-16T00:00:00+00:00", "url": f"https://example.com/{i}"}
    for i in range(5)
]


@pytest.fixture()
def mock_fetchers():
    """Patch all three fetch functions with mocks returning valid data."""
    with (
        patch("scripts.test_full_fetch.fetch_fundamentals", return_value=MOCK_FUNDAMENTALS) as m_fund,
        patch("scripts.test_full_fetch.fetch_technicals", return_value=MOCK_TECHNICALS) as m_tech,
        patch("scripts.test_full_fetch.fetch_news", return_value=MOCK_NEWS) as m_news,
    ):
        yield m_fund, m_tech, m_news


def test_full_fetch_script_exists():
    """scripts/test_full_fetch.py is importable as a module."""
    import scripts.test_full_fetch  # noqa: F401


def test_full_fetch_returns_fundamentals_keys(mock_fetchers):
    """Orchestrator returns fundamentals with required keys."""
    result = run_full_fetch("SOFI")
    fund = result["fundamentals"]
    for key in ("price", "market_cap", "pe_ratio", "revenue_growth_yoy"):
        assert key in fund, f"Missing key: {key}"


def test_full_fetch_returns_technicals_keys(mock_fetchers):
    """Orchestrator returns technicals with required keys."""
    result = run_full_fetch("SOFI")
    tech = result["technicals"]
    for key in ("rsi_14", "macd_signal", "price_vs_50sma", "price_vs_200sma"):
        assert key in tech, f"Missing key: {key}"


def test_full_fetch_returns_five_news_headlines(mock_fetchers):
    """News section is a list of exactly 5 dicts each containing 'headline'."""
    result = run_full_fetch("SOFI")
    news = result["news"]
    assert isinstance(news, list)
    assert len(news) == 5
    for item in news:
        assert "headline" in item


def test_full_fetch_wall_clock_under_30s(mock_fetchers):
    """Full concurrent fetch completes in under 30 seconds."""
    start = time.time()
    run_full_fetch("SOFI")
    elapsed = time.time() - start
    assert elapsed < 30, f"Took {elapsed:.2f}s, exceeds 30s limit"


def test_full_fetch_exit_code_zero_on_success(mock_fetchers):
    """Script exits 0 when all fetches succeed."""
    with patch("sys.argv", ["test_full_fetch.py", "SOFI"]):
        from scripts.test_full_fetch import main
        code = main()
    assert code == 0


def test_full_fetch_exit_code_one_on_failure():
    """Script exits 1 when a fetch raises an exception."""
    with (
        patch("scripts.test_full_fetch.fetch_fundamentals", side_effect=RuntimeError("API down")),
        patch("scripts.test_full_fetch.fetch_technicals", return_value=MOCK_TECHNICALS),
        patch("scripts.test_full_fetch.fetch_news", return_value=MOCK_NEWS),
        patch("sys.argv", ["test_full_fetch.py", "SOFI"]),
    ):
        from scripts.test_full_fetch import main
        code = main()
    assert code == 1


def test_full_fetch_output_is_formatted_json(mock_fetchers, capsys):
    """Stdout output is valid JSON with indent-2 formatting."""
    with patch("sys.argv", ["test_full_fetch.py", "SOFI"]):
        from scripts.test_full_fetch import main
        main()
    captured = capsys.readouterr()
    data = json.loads(captured.out)
    # Verify indent-2 by re-serializing and comparing
    expected_output = json.dumps(data, indent=2)
    assert captured.out.strip() == expected_output.strip()


def test_full_fetch_uses_threadpoolexecutor_max_workers_3(mock_fetchers):
    """ThreadPoolExecutor is instantiated with max_workers=3."""
    import concurrent.futures
    with patch("scripts.test_full_fetch.ThreadPoolExecutor", wraps=concurrent.futures.ThreadPoolExecutor) as mock_tpe:
        run_full_fetch("SOFI")
    mock_tpe.assert_called_once_with(max_workers=3)


def test_full_fetch_works_for_nvda():
    """All three result sections present and non-empty for NVDA."""
    nvda_fundamentals = {**MOCK_FUNDAMENTALS, "symbol": "NVDA"}
    nvda_technicals = {**MOCK_TECHNICALS, "symbol": "NVDA"}
    with (
        patch("scripts.test_full_fetch.fetch_fundamentals", return_value=nvda_fundamentals),
        patch("scripts.test_full_fetch.fetch_technicals", return_value=nvda_technicals),
        patch("scripts.test_full_fetch.fetch_news", return_value=MOCK_NEWS),
    ):
        result = run_full_fetch("NVDA")
    assert "fundamentals" in result and result["fundamentals"]
    assert "technicals" in result and result["technicals"]
    assert "news" in result and result["news"]

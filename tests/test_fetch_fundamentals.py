"""Tests for scripts.fetch_fundamentals — yfinance fundamentals for one symbol."""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock, patch

import pytest


# --- yfinance info stub ---------------------------------------------------

FULL_INFO = {
    "currentPrice": 12.34,
    "marketCap": 9_000_000_000,
    "trailingPE": 25.6,
    "revenueGrowth": 0.34,
    "debtToEquity": 45.2,
    "floatShares": 800_000_000,
    "sector": "Financial Services",
    "industry": "Credit Services",
}

REQUIRED_KEYS = [
    "symbol",
    "price",
    "market_cap",
    "pe_ratio",
    "revenue_growth_yoy",
    "debt_equity",
    "float_shares",
    "sector",
    "industry",
]


def _mock_ticker(info: dict | None = None):
    """Return a mock yfinance.Ticker whose .info returns *info*."""
    ticker = MagicMock()
    ticker.info = info if info is not None else FULL_INFO
    return ticker


# ---------------------------------------------------------------------------


class TestOutputContainsAllRequiredKeys:
    def test_all_keys_present(self):
        from scripts.fetch_fundamentals import fetch_fundamentals

        with patch("scripts.fetch_fundamentals.yfinance.Ticker", return_value=_mock_ticker()):
            result = fetch_fundamentals("SOFI")

        for key in REQUIRED_KEYS:
            assert key in result, f"Missing key: {key}"


class TestMissingFieldsReturnNone:
    def test_missing_fields_are_none(self):
        from scripts.fetch_fundamentals import fetch_fundamentals

        sparse_info = {"currentPrice": 5.0}  # most keys absent
        with patch(
            "scripts.fetch_fundamentals.yfinance.Ticker",
            return_value=_mock_ticker(sparse_info),
        ):
            result = fetch_fundamentals("SOFI")

        assert result["market_cap"] is None
        assert result["pe_ratio"] is None
        assert result["revenue_growth_yoy"] is None
        assert result["debt_equity"] is None
        assert result["float_shares"] is None
        assert result["sector"] is None
        assert result["industry"] is None


class TestOutputIsValidJson:
    def test_stdout_is_parseable_json(self, capsys):
        from scripts.fetch_fundamentals import main

        with patch("scripts.fetch_fundamentals.yfinance.Ticker", return_value=_mock_ticker()):
            with patch.object(sys, "argv", ["fetch_fundamentals.py", "SOFI"]):
                main()

        captured = capsys.readouterr()
        parsed = json.loads(captured.out)
        assert isinstance(parsed, dict)


class TestNoNumpyTypesInOutput:
    def test_numpy_values_converted(self):
        np = pytest.importorskip("numpy")
        from scripts.fetch_fundamentals import fetch_fundamentals

        numpy_info = {
            "currentPrice": np.float64(12.34),
            "marketCap": np.int64(9_000_000_000),
            "trailingPE": np.float64(25.6),
            "revenueGrowth": np.float64(0.34),
            "debtToEquity": np.float64(45.2),
            "floatShares": np.int64(800_000_000),
            "sector": "Tech",
            "industry": "Software",
        }
        with patch(
            "scripts.fetch_fundamentals.yfinance.Ticker",
            return_value=_mock_ticker(numpy_info),
        ):
            result = fetch_fundamentals("TEST")

        # Every value must be a native Python type
        for key, val in result.items():
            assert type(val) in (str, float, int, type(None)), (
                f"{key} has non-native type {type(val)}"
            )

        # Must be JSON-serializable
        json.dumps(result)


class TestCliAcceptsSymbolArgument:
    def test_symbol_in_output(self, capsys):
        from scripts.fetch_fundamentals import main

        with patch("scripts.fetch_fundamentals.yfinance.Ticker", return_value=_mock_ticker()):
            with patch.object(sys, "argv", ["fetch_fundamentals.py", "NVDA"]):
                main()

        parsed = json.loads(capsys.readouterr().out)
        assert parsed["symbol"] == "NVDA"


class TestNoArgumentExitsNonzero:
    def test_exits_without_symbol(self):
        from scripts.fetch_fundamentals import main

        with patch.object(sys, "argv", ["fetch_fundamentals.py"]):
            with pytest.raises(SystemExit) as exc_info:
                main()
            assert exc_info.value.code != 0


class TestScriptImportableWithoutSideEffects:
    def test_import_no_side_effects(self):
        """Importing the module must not trigger network calls or sys.exit."""
        import importlib

        with patch("scripts.fetch_fundamentals.yfinance.Ticker") as mock_tk:
            importlib.reload(__import__("scripts.fetch_fundamentals"))
            mock_tk.assert_not_called()

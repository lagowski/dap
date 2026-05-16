"""Tests for scripts/sync_symbols.py — mocked HTTP + DB."""

from __future__ import annotations

import sys
from unittest.mock import MagicMock, call, patch

import httpx
import pytest


# -- Sample API response fixtures --

def _make_symbols() -> list[dict[str, str]]:
    return [
        {"symbol": "AAPL", "asset_class": "CFD_STOCK"},
        {"symbol": "MSFT", "asset_class": "CFD_STOCK"},
        {"symbol": "GOOGL", "asset_class": "CFD_STOCK"},
        {"symbol": "EURUSD", "asset_class": "FOREX"},
        {"symbol": "BTCUSD", "asset_class": "CRYPTO"},
    ]


def _mock_response(symbols: list[dict[str, str]]) -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = 200
    resp.json.return_value = symbols
    resp.raise_for_status.return_value = None
    return resp


# -- Tests --


@patch("scripts.sync_symbols.psycopg.connect")
@patch("scripts.sync_symbols.httpx.get")
def test_fetch_symbols_calls_gateway_url(
    mock_get: MagicMock,
    mock_connect: MagicMock,
) -> None:
    """sync_symbols() sends GET to the MT5 gateway URL."""
    from scripts.sync_symbols import sync_symbols

    mock_get.return_value = _mock_response(_make_symbols())
    mock_connect.return_value.__enter__ = MagicMock(return_value=MagicMock())
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    cur = MagicMock()
    mock_connect.return_value.__enter__.return_value.cursor.return_value.__enter__ = (
        MagicMock(return_value=cur)
    )
    mock_connect.return_value.__enter__.return_value.cursor.return_value.__exit__ = (
        MagicMock(return_value=False)
    )

    sync_symbols()

    mock_get.assert_called_once()
    url = mock_get.call_args[0][0]
    assert url == "http://10.0.0.1:8003/api/market/symbols"


@patch("scripts.sync_symbols.psycopg.connect")
@patch("scripts.sync_symbols.httpx.get")
def test_filters_only_cfd_stock_asset_class(
    mock_get: MagicMock,
    mock_connect: MagicMock,
) -> None:
    """Only CFD_STOCK entries reach the DB upsert."""
    from scripts.sync_symbols import sync_symbols

    mock_get.return_value = _mock_response(_make_symbols())
    conn = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    cur = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    sync_symbols()

    # executemany should receive exactly the 3 CFD_STOCK symbols
    cur.executemany.assert_called_once()
    params = cur.executemany.call_args[0][1]
    symbols = [p[0] for p in params]
    assert sorted(symbols) == ["AAPL", "GOOGL", "MSFT"]


@patch("scripts.sync_symbols.psycopg.connect")
@patch("scripts.sync_symbols.httpx.get")
def test_upserts_with_on_conflict_do_update(
    mock_get: MagicMock,
    mock_connect: MagicMock,
) -> None:
    """SQL contains INSERT INTO cfd_symbols ... ON CONFLICT (symbol) DO UPDATE."""
    from scripts.sync_symbols import sync_symbols

    mock_get.return_value = _mock_response(_make_symbols())
    conn = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    cur = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    sync_symbols()

    sql = cur.executemany.call_args[0][0]
    assert "INSERT INTO cfd_symbols" in sql
    assert "ON CONFLICT (symbol) DO UPDATE" in sql


@patch("scripts.sync_symbols.psycopg.connect")
@patch("scripts.sync_symbols.httpx.get")
def test_last_sync_timestamp_set_on_upsert(
    mock_get: MagicMock,
    mock_connect: MagicMock,
) -> None:
    """Upsert SQL includes last_sync in the SET clause."""
    from scripts.sync_symbols import sync_symbols

    mock_get.return_value = _mock_response(_make_symbols())
    conn = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    cur = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    sync_symbols()

    sql = cur.executemany.call_args[0][0]
    assert "last_sync" in sql


@patch("scripts.sync_symbols.psycopg.connect")
@patch("scripts.sync_symbols.httpx.get")
def test_prints_synced_count_to_stdout(
    mock_get: MagicMock,
    mock_connect: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Output contains 'Synced 3 CFD stocks'."""
    from scripts.sync_symbols import sync_symbols

    mock_get.return_value = _mock_response(_make_symbols())
    conn = MagicMock()
    mock_connect.return_value.__enter__ = MagicMock(return_value=conn)
    mock_connect.return_value.__exit__ = MagicMock(return_value=False)
    cur = MagicMock()
    conn.cursor.return_value.__enter__ = MagicMock(return_value=cur)
    conn.cursor.return_value.__exit__ = MagicMock(return_value=False)

    sync_symbols()

    captured = capsys.readouterr()
    assert "Synced 3 CFD stocks" in captured.out


@patch("scripts.sync_symbols.httpx.get")
def test_http_error_exits_nonzero(mock_get: MagicMock) -> None:
    """HTTP error triggers sys.exit(1)."""
    from scripts.sync_symbols import sync_symbols

    request = httpx.Request("GET", "http://10.0.0.1:8003/api/market/symbols")
    response = httpx.Response(500, request=request)
    mock_get.return_value = response  # raise_for_status will raise

    with pytest.raises(SystemExit) as exc_info:
        sync_symbols()

    assert exc_info.value.code != 0


@patch("scripts.sync_symbols.httpx.get")
def test_http_error_logs_message_before_exit(
    mock_get: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """On HTTP failure, error message printed to stderr before exit."""
    from scripts.sync_symbols import sync_symbols

    request = httpx.Request("GET", "http://10.0.0.1:8003/api/market/symbols")
    response = httpx.Response(500, request=request)
    mock_get.return_value = response

    with pytest.raises(SystemExit):
        sync_symbols()

    captured = capsys.readouterr()
    assert "error" in captured.err.lower() or "Error" in captured.err


def test_script_importable_without_side_effects() -> None:
    """Importing sync_symbols doesn't trigger HTTP calls or DB connections."""
    # If this test runs at all without error, the import guard works.
    from scripts.sync_symbols import sync_symbols  # noqa: F401

    assert callable(sync_symbols)

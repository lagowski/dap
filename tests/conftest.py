"""Shared test fixtures for CFD tests."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest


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

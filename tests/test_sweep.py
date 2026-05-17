"""Tests for cfd.sweep — watchlist sweep orchestrator, rate limiter, Telegram."""

from __future__ import annotations

import asyncio
import sys
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Mock helpers
# ---------------------------------------------------------------------------

_SYMBOLS = ["RKLB", "SOFI", "PLTR"]


def _make_result(symbol: str, score: float = 0.75) -> dict:
    return {
        "run_id": f"run-{symbol}",
        "symbol": symbol,
        "strategy": "small-cap",
        "decision": "BUY" if score >= 0.5 else "PASS",
        "score": score,
        "raw_inputs": {
            "sector": {"sector_name": "Tech"},
            "fundamentals": {"sector": "Technology"},
        },
    }


async def _fake_research_run(symbol: str, strategy: str = "small-cap", **kw) -> dict:
    return _make_result(symbol)


def _fake_fetch_watchlist(watchlist: str) -> list[str]:
    return list(_SYMBOLS)


def _fake_batch_write(results, watchlist):
    pass


async def _fake_send_message(text: str) -> None:
    pass


# ---------------------------------------------------------------------------
# Sweep tests
# ---------------------------------------------------------------------------


async def test_sweep_runs_research_for_each_watchlist_symbol():
    """Each symbol from watchlist triggers exactly one research.run() call."""
    calls: list[str] = []

    async def _tracking_run(symbol, strategy="small-cap", **kw):
        calls.append(symbol)
        return _make_result(symbol)

    with patch("cfd.sweep._run_one", side_effect=_tracking_run):
        from cfd.sweep import run_sweep

        result = await run_sweep(
            "small-cap-tech",
            _fetch_watchlist=_fake_fetch_watchlist,
            _batch_write=_fake_batch_write,
            _send_message=_fake_send_message,
        )

    assert sorted(calls) == sorted(_SYMBOLS)
    assert len(result["ranked"]) == 3


async def test_sweep_skips_failed_symbol_and_continues():
    """One research.run() raises → sweep returns 2 successes + 1 failure."""
    call_count = 0

    async def _failing_run(symbol, strategy="small-cap", **kw):
        nonlocal call_count
        call_count += 1
        if symbol == "SOFI":
            raise RuntimeError("API error")
        return _make_result(symbol)

    with patch("cfd.sweep._run_one", side_effect=_failing_run):
        from cfd.sweep import run_sweep

        result = await run_sweep(
            "small-cap-tech",
            _fetch_watchlist=_fake_fetch_watchlist,
            _batch_write=_fake_batch_write,
            _send_message=_fake_send_message,
        )

    assert len(result["ranked"]) == 2
    assert "SOFI" in result["failures"]
    assert result["total"] == 3


async def test_sweep_batch_writes_results_to_cfd_research_runs():
    """Mock batch write receives all successful results."""
    written: list = []

    def _capture_write(results, watchlist):
        written.extend(results)

    with patch("cfd.sweep._run_one", side_effect=_fake_research_run):
        from cfd.sweep import run_sweep

        await run_sweep(
            "small-cap-tech",
            _fetch_watchlist=_fake_fetch_watchlist,
            _batch_write=_capture_write,
            _send_message=_fake_send_message,
        )

    assert len(written) == 3
    symbols_written = {r["symbol"] for r in written}
    assert symbols_written == set(_SYMBOLS)


async def test_dry_run_validates_watchlist_without_calling_research(capsys):
    """dry_run=True prints symbols, never invokes research."""
    research_called = False

    async def _should_not_run(symbol, strategy="small-cap", **kw):
        nonlocal research_called
        research_called = True
        return _make_result(symbol)

    with patch("cfd.sweep._run_one", side_effect=_should_not_run):
        from cfd.sweep import run_sweep

        result = await run_sweep(
            "small-cap-tech",
            dry_run=True,
            _fetch_watchlist=_fake_fetch_watchlist,
            _batch_write=_fake_batch_write,
            _send_message=_fake_send_message,
        )

    assert research_called is False
    assert result["dry_run"] is True
    captured = capsys.readouterr()
    for sym in _SYMBOLS:
        assert sym in captured.out


# ---------------------------------------------------------------------------
# CLI tests
# ---------------------------------------------------------------------------


def test_sweep_cli_entry_point_parses_watchlist_flag():
    """--watchlist arg correctly propagated to run_sweep."""
    captured_kwargs: dict = {}

    # Use a sync wrapper to avoid asyncio.run() conflict with pytest-asyncio
    def _fake_asyncio_run(coro):
        # Extract the args passed to run_sweep from the coroutine
        # We capture in the patched run_sweep instead
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    async def _capture_sweep(watchlist, **kwargs):
        captured_kwargs["watchlist"] = watchlist
        captured_kwargs.update(kwargs)
        return {"ranked": [], "failures": [], "total": 0, "runtime_seconds": 0}

    with patch("cfd.sweep.run_sweep", side_effect=_capture_sweep):
        with patch("cfd.sweep.asyncio.run", side_effect=_fake_asyncio_run):
            with patch("sys.argv", ["cfd.sweep", "--watchlist", "small-cap-tech"]):
                from cfd.sweep import main

                exit_code = main()

    assert exit_code == 0
    assert captured_kwargs["watchlist"] == "small-cap-tech"


def test_sweep_cli_concurrency_flag_sets_semaphore_limit():
    """--concurrency 3 argument results in concurrency=3 passed to sweep."""
    captured_kwargs: dict = {}

    def _fake_asyncio_run(coro):
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    async def _capture_sweep(watchlist, **kwargs):
        captured_kwargs.update(kwargs)
        return {"ranked": [], "failures": [], "total": 0, "runtime_seconds": 0}

    with patch("cfd.sweep.run_sweep", side_effect=_capture_sweep):
        with patch("cfd.sweep.asyncio.run", side_effect=_fake_asyncio_run):
            with patch("sys.argv", ["cfd.sweep", "--watchlist", "test", "--concurrency", "3"]):
                from cfd.sweep import main

                main()

    assert captured_kwargs["concurrency"] == 3


# ---------------------------------------------------------------------------
# Telegram tests
# ---------------------------------------------------------------------------


def test_telegram_summary_contains_top_10_and_fail_count():
    """Formatted message includes top 10 ranked symbols and failure count."""
    results = [_make_result(f"SYM{i}", score=0.9 - i * 0.05) for i in range(12)]
    for r in results:
        r["sector"] = "Tech"

    from cfd.telegram import format_sweep_summary

    msg = format_sweep_summary(
        results, watchlist="small-cap-tech", total_symbols=14, failed_count=2, runtime_seconds=512
    )

    # Exactly 10 ranked lines (numbered 1-10)
    ranked_lines = [line for line in msg.split("\n") if ". SYM" in line]
    assert len(ranked_lines) == 10

    assert "2 failed" in msg
    assert "14 symbols" in msg


async def test_telegram_send_message_posts_to_bot_api(monkeypatch):
    """send_message() calls Telegram Bot API with correct token/chat_id."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "test-token-123")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99999")

    posted_url = None
    posted_json = None

    async def _mock_post(self, url, **kwargs):
        nonlocal posted_url, posted_json
        posted_url = url
        posted_json = kwargs.get("json")
        return MagicMock(status_code=200, raise_for_status=lambda: None)

    import httpx

    with patch.object(httpx.AsyncClient, "post", new=_mock_post):
        from cfd.telegram import send_message

        await send_message("Hello sweep!")

    assert "test-token-123" in posted_url
    assert posted_json["chat_id"] == "99999"
    assert posted_json["text"] == "Hello sweep!"


# ---------------------------------------------------------------------------
# Rate limiter tests
# ---------------------------------------------------------------------------


async def test_rate_limiter_enforces_max_calls_per_period():
    """56+ concurrent acquires on RateLimiter(55, 60) are throttled."""
    from cfd.rate_limiter import RateLimiter

    limiter = RateLimiter(max_calls=55, period=60)

    start = time.monotonic()
    for _ in range(60):
        await limiter.acquire()
    elapsed = time.monotonic() - start

    # 55 go through instantly, remaining 5 need refill → some delay
    assert elapsed >= 0.5


async def test_rate_limiter_allows_calls_within_budget():
    """55 acquires on RateLimiter(55, 60) all complete without delay."""
    from cfd.rate_limiter import RateLimiter

    limiter = RateLimiter(max_calls=55, period=60)

    start = time.monotonic()
    for _ in range(55):
        await limiter.acquire()
    elapsed = time.monotonic() - start

    assert elapsed < 0.5

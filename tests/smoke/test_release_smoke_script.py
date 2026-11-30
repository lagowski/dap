"""``scripts/release-smoke.sh`` against a real engine process (#1093).

Starts the engine (SQLite under ``tmp_path``) with the example package on its
``PYTHONPATH``, runs the script, and checks that the user, agent, pipeline and
run counts are back to their starting values. Also runs ``--sweep --dry-run``
with a superuser API token in ``DAP_SERVICE_TOKEN`` and checks the token is
never printed.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "release-smoke.sh"
EXAMPLE_DIR = REPO_ROOT / "examples" / "python-func-pipeline"
TABLES = ("users", "agents", "pipelines", "runs", "api_tokens")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _request(url: str, *, data: bytes | None = None, headers: dict[str, str] | None = None) -> Any:
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read() or b"null")


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[tuple[str, Path]]:
    port = _free_port()
    db = tmp_path / "state.db"
    env = {
        **os.environ,
        "DAP_DB_PATH": str(db),
        "DAP_ENGINE_HOST": "127.0.0.1",
        "DAP_ENGINE_PORT": str(port),
        "DAP_AUTH_JWT_SECRET": "release-smoke-test-secret-32-chars-x",
        "PYTHONPATH": os.pathsep.join(
            p for p in (str(EXAMPLE_DIR), os.environ.get("PYTHONPATH", "")) if p
        ),
    }
    env.pop("DAP_DATABASE_URL", None)
    log = (tmp_path / "engine.log").open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-m", "dap_engine"],
        env=env,
        cwd=tmp_path,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                _request(f"{url}/health")
                break
            except (urllib.error.URLError, ConnectionError, OSError):
                if proc.poll() is not None or time.monotonic() > deadline:
                    log.flush()
                    tail = (tmp_path / "engine.log").read_text(errors="replace")[-2000:]
                    pytest.fail(f"engine did not start:\n{tail}")
                time.sleep(0.25)
        yield url, db
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        log.close()


def _counts(db: Path) -> dict[str, int]:
    with sqlite3.connect(db) as conn:
        return {t: int(conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]) for t in TABLES}


def _script(url: str, *args: str, **extra_env: str) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k not in {"DAP_SERVICE_TOKEN", "DAP_SMOKE_PIP"}}
    env.update({"DAP_ENGINE_URL": url, "DAP_SMOKE_TIMEOUT": "60", **extra_env})
    return subprocess.run(
        ["bash", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )


def _superuser_token(url: str, db: Path) -> str:
    email, password = "sweeper@example.org", "sweeper-password-123"
    _request(
        f"{url}/auth/register",
        data=json.dumps({"email": email, "password": password}).encode(),
        headers={"Content-Type": "application/json"},
    )
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE users SET is_superuser = 1 WHERE email = ?", (email,))
    jwt = _request(
        f"{url}/auth/jwt/login",
        data=urllib.parse.urlencode({"username": email, "password": password}).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )["access_token"]
    created = _request(
        f"{url}/auth/api-tokens",
        data=json.dumps({"name": "release-sweep"}).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {jwt}"},
    )
    return str(created["token"])


def test_release_smoke_script_cleans_up_after_itself(engine: tuple[str, Path]) -> None:
    url, db = engine
    before = _counts(db)

    result = _script(url)

    assert result.returncode == 0, result.stderr
    assert "paused at gate" in result.stderr
    assert "cleanup: deleted throwaway user dap-smoke-" in result.stderr
    assert _counts(db) == before


def test_release_smoke_script_fails_when_the_engine_is_down() -> None:
    result = _script(f"http://127.0.0.1:{_free_port()}")
    assert result.returncode != 0
    assert "FAIL" in result.stderr


def test_release_smoke_sweep_uses_the_service_token_without_printing_it(
    engine: tuple[str, Path],
) -> None:
    url, db = engine
    token = _superuser_token(url, db)

    missing = _script(url, "--sweep")
    assert missing.returncode == 2
    assert "DAP_SERVICE_TOKEN" in missing.stderr

    result = _script(url, "--sweep", "--dry-run", DAP_SERVICE_TOKEN=token)
    assert result.returncode == 0, result.stderr
    body = json.loads(result.stdout)
    assert body["dry_run"] is True
    assert set(body["counts"]) >= {"users", "agents", "pipelines", "runs"}
    assert token not in result.stdout + result.stderr

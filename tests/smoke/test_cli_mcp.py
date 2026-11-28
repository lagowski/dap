"""``dap mcp`` (#1046): the stdio MCP server, driven by the official MCP client.

Each test spawns ``python -m dap_cli mcp --headless`` as a subprocess and talks
to it over stdin/stdout with ``mcp.client.stdio``. The server runs a throwaway
in-process engine (temp SQLite, ASGI transport): no port, no network. The
remote-engine path is driven in-process, over an ``httpx.MockTransport``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from dap_cli.commands.mcp import DapTools, Redactor, _engine_client, build_server, collect_secrets
from mcp import ClientSession, StdioServerParameters
from mcp.client.client import Client
from mcp.client.stdio import stdio_client

EXAMPLE_BUNDLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "python-func-pipeline"
    / "example.pipeline-bundle.json"
)

SAFE_TOOLS = {
    "list_pipelines",
    "describe_pipeline",
    "run_pipeline",
    "run_status",
    "reject_gate",
}
TOOLS = SAFE_TOOLS | {"approve_gate"}

# The flags the full flow needs: the human's pipeline, and approve_gate.
TRUSTING = ("--pipeline", str(EXAMPLE_BUNDLE), "--allow-approve")

# Upper-case so the example's ``shout`` node (which upper-cases the greeting)
# writes the very same value into the state a second time.
SENTINEL = "SENTINEL" + secrets.token_hex(12).upper()
TOKEN_SENTINEL = "TOKENSENTINEL" + secrets.token_hex(12).upper()

_DEADLINE_S = 120.0


def _params(cwd: Path, *flags: str) -> StdioServerParameters:
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "dap_cli", "mcp", "--headless", *flags],
        cwd=str(cwd),
        env={
            # A secret the server process holds, and an API token: neither may
            # come back in a tool result even when a run's state carries it.
            "DAP_MCP_TEST_SECRET": SENTINEL,
            "DAP_AUTH_TOKEN": TOKEN_SENTINEL,
            "PYTHONDONTWRITEBYTECODE": "1",
        },
    )


class _Recorder:
    """Call tools and keep every raw result text, to scan for leaked secrets."""

    def __init__(self, session: ClientSession) -> None:
        self.session = session
        self.texts: list[str] = []

    async def call(self, name: str, **arguments: Any) -> dict[str, Any]:
        result = await self.session.call_tool(name, arguments)
        text = "".join(getattr(block, "text", "") for block in getattr(result, "content", []))
        self.texts.append(text)
        self.texts.append(json.dumps(getattr(result, "structured_content", None), default=str))
        assert not getattr(result, "is_error", False), text
        data: dict[str, Any] = json.loads(text)
        return data

    async def wait_for(self, run_id: str, *, statuses: set[str]) -> dict[str, Any]:
        with anyio.fail_after(_DEADLINE_S):
            while True:
                status = await self.call("run_status", run_id=run_id)
                if status["final_status"] in statuses:
                    return status
                await anyio.sleep(0.2)

    def assert_no_secret(self) -> None:
        for text in self.texts:
            assert SENTINEL not in text, text
            assert TOKEN_SENTINEL not in text, text


async def _error_text(session: ClientSession, name: str, arguments: dict[str, Any]) -> str:
    """Call a tool that must be refused; its error text."""
    result = await session.call_tool(name, arguments)
    text = "".join(getattr(block, "text", "") for block in result.content)
    assert result.is_error, text
    return text


@pytest.fixture
def cwd(tmp_path: Path) -> Path:
    path = tmp_path / "cwd"
    path.mkdir()
    return path


async def test_lists_tools_and_runs_the_example_headless_to_completion(cwd: Path) -> None:
    async with (
        stdio_client(_params(cwd, *TRUSTING)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        listed = await session.list_tools()
        assert {tool.name for tool in listed.tools} == TOOLS

        rec = _Recorder(session)
        # The --pipeline bundle was imported at start: the model picks it by id.
        pipelines = await rec.call("list_pipelines")
        assert pipelines["total"] == 1, pipelines
        pipeline_id = pipelines["pipelines"][0]["id"]
        started = await rec.call(
            "run_pipeline",
            pipeline_id=pipeline_id,
            initial_state={"extensions": {"name": SENTINEL, "token": TOKEN_SENTINEL}},
        )
        run_id = started["run_id"]
        assert started["pipeline_id"] == pipeline_id

        paused = await rec.wait_for(run_id, statuses={"paused", "success", "failed", "aborted"})
        assert paused["final_status"] == "paused", paused
        assert paused["paused_at_node"] == "gate", paused
        # The state is returned, with the secret values scrubbed.
        assert "[REDACTED:DAP_MCP_TEST_SECRET]" in json.dumps(paused["state"]), paused

        approved = await rec.call("approve_gate", run_id=run_id, node_id="gate")
        assert approved["run_id"] == run_id

        done = await rec.wait_for(run_id, statuses={"success", "failed", "aborted"})
        assert done["final_status"] == "success", done
        assert {done["node_statuses"][n] for n in ("greet", "shout", "gate")} == {"success"}

        described = await rec.call("describe_pipeline", pipeline_id=pipeline_id)
        assert [n["id"] for n in described["nodes"]][:2] == ["greet", "shout"]
        assert described["gates"] == ["gate"]

        rerun = await rec.call("run_pipeline", pipeline_id=pipeline_id)
        assert rerun["pipeline_id"] == pipeline_id

        rec.assert_no_secret()
    assert list(cwd.iterdir()) == []  # nothing written to the caller's cwd


async def test_reject_gate_aborts_the_run(cwd: Path) -> None:
    async with (
        stdio_client(_params(cwd, "--pipeline", str(EXAMPLE_BUNDLE))) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        rec = _Recorder(session)
        pipeline_id = (await rec.call("list_pipelines"))["pipelines"][0]["id"]
        started = await rec.call("run_pipeline", pipeline_id=pipeline_id)
        run_id = started["run_id"]
        await rec.wait_for(run_id, statuses={"paused"})

        wrong = await _error_text(session, "reject_gate", {"run_id": run_id, "node_id": "greet"})
        assert "not waiting at gate" in wrong, wrong

        rejected = await rec.call("reject_gate", run_id=run_id, node_id="gate")
        assert rejected["run_id"] == run_id

        done = await rec.wait_for(run_id, statuses={"success", "failed", "aborted"})
        assert done["final_status"] == "aborted", done
        assert done["node_statuses"].get("gate") != "success", done


async def test_a_refused_call_is_an_error_result_without_secrets(cwd: Path) -> None:
    async with (
        stdio_client(_params(cwd)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        result = await session.call_tool("run_status", {"run_id": f"no-such-run-{SENTINEL}"})
        assert result.is_error
        text = "".join(getattr(block, "text", "") for block in result.content)
        assert "404" in text, text
        assert SENTINEL not in text, text


async def test_without_pipeline_the_headless_engine_is_empty(cwd: Path) -> None:
    async with (
        stdio_client(_params(cwd)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        assert (await session.call_tool("list_pipelines", {})).structured_content == {
            "pipelines": [],
            "total": 0,
        }


def test_pipeline_without_headless_is_refused(cwd: Path) -> None:
    # CI sets GITHUB_ACTIONS / FORCE_COLOR, which makes Typer's Rich error panel
    # emit ANSI codes and wrap at 80 columns; ask for plain, wide output.
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in {"FORCE_COLOR", "PY_COLORS", "GITHUB_ACTIONS", "TTY_COMPATIBLE"}
    }
    env.update({"NO_COLOR": "1", "TERM": "dumb", "COLUMNS": "200"})
    done = subprocess.run(
        [sys.executable, "-m", "dap_cli", "mcp", "--pipeline", str(EXAMPLE_BUNDLE)],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    stderr = re.sub(r"\x1b\[[0-9;]*m", "", done.stderr)
    assert done.returncode == 2, stderr
    assert "--headless" in stderr, stderr


async def test_approve_gate_is_absent_without_allow_approve(cwd: Path) -> None:
    async with (
        stdio_client(_params(cwd)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        listed = await session.list_tools()
        assert {tool.name for tool in listed.tools} == SAFE_TOOLS
        text = await _error_text(session, "approve_gate", {"run_id": "r", "node_id": "gate"})
        assert "approve_gate" in text, text


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("run_status", {"run_id": "../pipelines"}),
        ("describe_pipeline", {"pipeline_id": "../agents"}),
        ("reject_gate", {"run_id": "x/../../pipelines", "node_id": "gate"}),
        ("run_pipeline", {"pipeline_id": "../runs"}),
    ],
)
async def test_a_path_traversal_id_is_refused(
    cwd: Path, tool: str, arguments: dict[str, str]
) -> None:
    async with (
        stdio_client(_params(cwd)) as (read, write),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        text = await _error_text(session, tool, arguments)
        assert "invalid" in text, text


@contextlib.asynccontextmanager
async def _remote(
    handler: Any,
    environ: dict[str, str],
    *,
    allow_approve: bool = False,
) -> Any:
    """The server against a 'remote' engine, an in-process MockTransport."""
    redactor = Redactor(collect_secrets(environ, TOKEN_SENTINEL))
    with _engine_client(
        headless=False,
        engine="http://engine.invalid",
        token=TOKEN_SENTINEL,
        redactor=redactor,
        transport=httpx.MockTransport(handler),
    ) as client:
        server = build_server(DapTools(client), redactor, allow_approve=allow_approve)
        async with Client(server) as session:
            yield session


class _Engine:
    """A fake remote engine: records requests; one paused run, imports succeed."""

    def __init__(self) -> None:
        self.requests: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(f"{request.method} {request.url.path}")
        if request.method == "POST" and request.url.path == "/pipelines/import":
            return httpx.Response(201, json={"id": "p1"})
        if request.method == "POST" and request.url.path == "/runs":
            return httpx.Response(201, json={"id": "r1", "final_status": "running"})
        if request.url.path == "/runs/r1":
            return httpx.Response(
                200, json={"id": "r1", "final_status": "paused", "paused_at_node": "gate"}
            )
        return httpx.Response(404, json={"detail": "not found"})

    @property
    def posts(self) -> list[str]:
        return [r for r in self.requests if r.startswith("POST")]


async def _call(session: Any, tool: str, arguments: dict[str, Any]) -> tuple[bool, str]:
    result = await session.call_tool(tool, arguments)
    text = "".join(getattr(block, "text", "") for block in result.content)
    return bool(result.is_error), text


async def test_run_pipeline_takes_no_bundle_path() -> None:
    async with _remote(_Engine(), {}) as session:
        listed = await session.list_tools()
    schema = next(t.input_schema for t in listed.tools if t.name == "run_pipeline")
    assert set(schema["properties"]) == {"pipeline_id", "initial_state"}, schema
    assert schema["required"] == ["pipeline_id"], schema
    assert schema["additionalProperties"] is False, schema


@pytest.mark.parametrize(
    "arguments",
    [
        {"bundle_path": str(EXAMPLE_BUNDLE)},
        {"pipeline_id": "p1", "bundle_path": str(EXAMPLE_BUNDLE)},
    ],
)
async def test_a_call_carrying_bundle_path_is_refused_before_any_request(
    arguments: dict[str, str],
) -> None:
    engine = _Engine()
    async with _remote(engine, {}) as session:
        bad, text = await _call(session, "run_pipeline", arguments)
    assert bad, text
    assert "bundle_path" in text and "xtra" in text, text  # pydantic: "Extra inputs ..."
    assert engine.requests == []


async def test_run_pipeline_by_id_starts_a_run_and_imports_nothing() -> None:
    engine = _Engine()
    async with _remote(engine, {}) as session:
        bad, text = await _call(session, "run_pipeline", {"pipeline_id": "p1"})
    assert not bad, text
    assert engine.posts == ["POST /runs"]


@pytest.mark.parametrize("run_id", ["%2e%2e", "r1/", "..", "r1\n", "r1%2F..%2Fpipelines"])
async def test_an_encoded_or_trailing_slash_id_is_refused_before_any_request(run_id: str) -> None:
    engine = _Engine()
    async with _remote(engine, {}, allow_approve=True) as session:
        for tool, arguments in (
            ("run_status", {"run_id": run_id}),
            ("approve_gate", {"run_id": run_id, "node_id": "gate"}),
            ("approve_gate", {"run_id": "r1", "node_id": run_id}),
        ):
            bad, text = await _call(session, tool, arguments)
            assert bad and "invalid" in text, (tool, text)
    assert engine.requests == []


async def test_approve_gate_at_the_wrong_node_is_refused() -> None:
    engine = _Engine()
    async with _remote(engine, {}, allow_approve=True) as session:
        bad, text = await _call(session, "approve_gate", {"run_id": "r1", "node_id": "greet"})
        assert bad and "not waiting at gate" in text, text
        assert engine.posts == []
        _, text = await _call(session, "approve_gate", {"run_id": "r1", "node_id": "gate"})
    assert engine.posts == ["POST /runs/r1/nodes/gate/approve"], text


async def test_remote_engine_gets_the_bearer_token_and_echoed_secrets_are_redacted() -> None:
    seen: list[str] = []
    short = "Ab9z"  # a short secret: 4 chars are enough to be scrubbed

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization", ""))
        echo = f"bad token {TOKEN_SENTINEL} with {short} and {SENTINEL}"
        if request.url.path == "/pipelines":
            return httpx.Response(401, json={"detail": echo})
        raise RuntimeError(echo)  # not an httpx error: the catch-all must redact it too

    environ = {"DAP_MCP_TEST_SECRET": SENTINEL, "SHORT_SECRET": short, "FLAG": "true"}
    async with _remote(handler, environ) as session:
        for tool, arguments in (("list_pipelines", {}), ("run_status", {"run_id": "r1"})):
            result = await session.call_tool(tool, arguments)
            text = "".join(getattr(block, "text", "") for block in result.content)
            assert result.is_error, text
            assert "[REDACTED:DAP_AUTH_TOKEN]" in text, text
            for secret in (TOKEN_SENTINEL, SENTINEL, short):
                assert secret not in text, text
    assert seen and set(seen) == {f"Bearer {TOKEN_SENTINEL}"}, seen

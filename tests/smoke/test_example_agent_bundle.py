"""The agent triage example bundle runs end to end with `github` as its tool (#813).

``examples/pipelines/agent-issue-triage.pipeline-bundle.json`` is one `agent` node
whose only tool is the `github` runtime. These tests import it through the real API
and run it through the real engine and the real registry: the agent resolves its
`github` tool from the same registry, so the tool call goes through the real
``GithubAdapter``. Only the edges are faked: the model is a scripted Anthropic client
(set as the registered agent adapter's client factory) and GitHub is an
``httpx.MockTransport`` serving one issue and accepting comments.
"""

from __future__ import annotations

import json
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from dap_engine.app import EngineConfig, create_app
from dap_runtimes.adapters.agent import AgentAdapter
from dap_runtimes.adapters.github import GithubAdapter
from fastapi.testclient import TestClient

from tests.smoke._auth import authed_test_client

BUNDLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "pipelines"
    / "agent-issue-triage.pipeline-bundle.json"
)
TOKEN = "ghp_SECRETtoken0123456789abcdefSECRET"
POLL_TIMEOUT_S = 10.0
COMMENT = "Asks to cache the dashboard because it's slow. Suggested label: type:feat."


class OneIssueGitHub:
    """Serves issue #7 of acme/widgets and records the comments posted to it."""

    def __init__(self) -> None:
        self.comments: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        path = request.url.path
        if request.method == "GET" and path == "/repos/acme/widgets/issues/7":
            return httpx.Response(
                200,
                json={
                    "number": 7,
                    "title": "Cache the dashboard",
                    "body": "It's slow.",
                    "state": "open",
                    "labels": [{"name": "area:dashboard"}],
                    "html_url": "https://github.com/acme/widgets/issues/7",
                },
            )
        if request.method == "POST" and path == "/repos/acme/widgets/issues/7/comments":
            self.comments.append(json.loads(request.content)["body"])
            return httpx.Response(
                201,
                json={
                    "id": 501,
                    "html_url": "https://github.com/acme/widgets/issues/7#issuecomment-501",
                },
            )
        return httpx.Response(404, json={"message": "Not Found"})


def _usage() -> SimpleNamespace:
    return SimpleNamespace(
        input_tokens=500,
        output_tokens=50,
        cache_creation_input_tokens=0,
        cache_read_input_tokens=0,
    )


def _tool_use(n: int, tool_input: dict[str, Any]) -> SimpleNamespace:
    block = SimpleNamespace(type="tool_use", id=f"tu_{n}", name="github", input=tool_input)
    return SimpleNamespace(content=[block], stop_reason="tool_use", usage=_usage())


class ScriptedModel:
    """An Anthropic client: read the issue, comment on it, then answer."""

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self.messages = SimpleNamespace(create=self._create)
        self._script = [
            _tool_use(1, {"op": "read_issue", "repo": "acme/widgets", "issue": 7}),
            _tool_use(2, {"op": "comment", "repo": "acme/widgets", "issue": 7, "body": COMMENT}),
            SimpleNamespace(
                content=[SimpleNamespace(type="text", text=f"Posted: {COMMENT}")],
                stop_reason="end_turn",
                usage=_usage(),
            ),
        ]

    async def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(json.loads(json.dumps(kwargs, default=str)))
        return self._script.pop(0)

    async def close(self) -> None:
        pass


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("GH_TOKEN", TOKEN)
    tmp = tempfile.mkdtemp(prefix="dap-agent-bundle-")
    app = create_app(
        EngineConfig(db_path=str(Path(tmp) / "state.db"), auth_jwt_secret="smoke-secret")
    )
    with authed_test_client(app) as c:
        yield c


def _import_and_run(client: TestClient) -> dict[str, Any]:
    imported = client.post("/pipelines/import", json=json.loads(BUNDLE.read_text()))
    assert imported.status_code == 201, imported.text
    started = client.post(
        "/runs",
        json={
            "pipeline_id": imported.json()["id"],
            "initial_state": {
                "repo": "acme/widgets",
                "branch": "main",
                "extensions": {"issue_number": 7},
            },
        },
    )
    assert started.status_code == 201, started.text
    run_id = started.json()["id"]
    deadline = time.monotonic() + POLL_TIMEOUT_S
    while time.monotonic() < deadline:
        run: dict[str, Any] = client.get(f"/runs/{run_id}").json()
        if run["final_status"] != "running":
            return run
        time.sleep(0.05)
    raise AssertionError(f"run {run_id} did not finish within {POLL_TIMEOUT_S}s")


def test_bundle_is_one_agent_node_with_github_as_its_only_tool() -> None:
    bundle = json.loads(BUNDLE.read_text())
    agents = bundle["bundled_agents"]
    assert [n["agent_id"] for n in bundle["pipeline"]["nodes"]] == ["tpl_agent_triage"]
    config = agents["tpl_agent_triage"]["runtime_config"]
    assert agents["tpl_agent_triage"]["runtime_id"] == "agent"
    assert [t["runtime_id"] for t in config["tools"]] == ["github"]
    # Bounded: the loop can't run away.
    assert config["max_turns"] > 0 and config["budget_usd"] > 0
    # The entry schema allows only the two non-destructive ops, and is closed.
    schema = config["tools"][0]["input_schema"]
    assert schema["properties"]["op"]["enum"] == ["read_issue", "comment"]
    assert schema["additionalProperties"] is False
    assert bundle["pipeline"]["defaults"]["requires_terminal_final_status"] is False
    # Keys are referenced by env var name only.
    assert "ghp_" not in BUNDLE.read_text() and "sk-ant" not in BUNDLE.read_text()


def test_bundle_runs_end_to_end_with_the_github_tool(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    registry = client.app.state.runtime_registry  # type: ignore[attr-defined]
    github = OneIssueGitHub()
    gh_adapter = registry.get("github")
    assert isinstance(gh_adapter, GithubAdapter)
    monkeypatch.setattr(gh_adapter, "_transport", httpx.MockTransport(github))
    model = ScriptedModel()
    agent = registry.get("agent")
    assert isinstance(agent, AgentAdapter)
    monkeypatch.setattr(agent, "_client_factory", lambda: model)

    run = _import_and_run(client)

    assert run["final_status"] == "success", run
    # The prompt was rendered from the run's state.
    first_prompt = json.dumps(model.requests[0]["messages"])
    assert "#7" in first_prompt and "acme/widgets" in first_prompt
    # The model was offered the entry's schema, not the runtime's full one.
    tools = model.requests[0]["tools"]
    assert [t["name"] for t in tools] == ["github"]
    assert tools[0]["input_schema"]["properties"]["op"]["enum"] == ["read_issue", "comment"]
    # The read_issue result went back to the model, and the comment went to GitHub.
    assert "Cache the dashboard" in json.dumps(model.requests[1]["messages"])
    assert github.comments == [COMMENT]
    assert len(model.requests) == 3
    assert TOKEN not in json.dumps(run)


def test_tool_input_outside_the_entry_schema_is_refused(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A model asking for an op the bundle doesn't allow never reaches GitHub."""
    registry = client.app.state.runtime_registry  # type: ignore[attr-defined]
    github = OneIssueGitHub()
    monkeypatch.setattr(registry.get("github"), "_transport", httpx.MockTransport(github))
    model = ScriptedModel()
    model._script[0] = _tool_use(
        1, {"op": "read_issue", "repo": "acme/widgets", "issue": 7, "token_env": "OTHER"}
    )
    monkeypatch.setattr(registry.get("agent"), "_client_factory", lambda: model)

    run = _import_and_run(client)

    assert run["final_status"] == "success", run
    refused = json.dumps(model.requests[1]["messages"])
    assert "refused tool input keys" in refused and "token_env" in refused
    # Only the later, valid comment call reached GitHub.
    assert github.comments == [COMMENT]

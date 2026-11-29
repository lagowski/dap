"""``/pipelines/generate``: the dashboard prompt box's engine side (cortex#1774 S5).

The generator is a stand-in Python script driven by the prompt text, so each
test exercises the real subprocess contract (argv, exit code, stdout JSON) and
the real import path, with no LLM.
"""

from __future__ import annotations

import json
import sys
import textwrap
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from dap_engine.app import EngineConfig, create_app
from fastapi.testclient import TestClient

from tests.smoke._auth import authed_test_client

_AGENT: dict[str, Any] = {
    "name": "Generated Step",
    "role": "task_selector",
    "runtime_id": "api-call",
    "runtime_config": {"provider": "anthropic", "model_id": "claude-haiku-4-5"},
    "prompt_template": "<agent_prompt><role>x</role></agent_prompt>",
    "input_schema": [],
    "output_schema": [],
    "constraints": [],
    "budget_limit_usd": None,
    "timeout_ms": 60_000,
}

BUNDLE: dict[str, Any] = {
    "schema_version": "pipeline-export/2",
    "_comment": "made by the fake generator",
    "pipeline": {
        "name": "Generated Triage",
        "description": "from a prompt",
        "schema_version": "langgraph/1.0",
        "state_schema_ref": "PipelineState.v1",
        "entry_point": "n1",
        "nodes": [{"id": "n1", "agent_id": "gen_step", "position": {"x": 0, "y": 0}}],
        "edges": [
            {"id": "e1", "source": "__start__", "target": "n1"},
            {"id": "e2", "source": "n1", "target": "__end__"},
        ],
        "defaults": {"max_attempts": 3, "budget_limit_usd": 5.0, "approval_required_nodes": []},
    },
    "bundled_agents": {"gen_step": _AGENT},
}

# The prompt picks the behaviour; argv[-1] must be the prompt (the contract).
_SCRIPT = textwrap.dedent(
    """
    import json, sys, time
    prompt = sys.argv[-1]
    bundle = json.loads(sys.argv[1])
    if prompt == "refuse":
        print("no valid spec after 2 attempts", file=sys.stderr); sys.exit(2)
    if prompt == "crash":
        print("Traceback: boom", file=sys.stderr); sys.exit(1)
    if prompt == "noise":
        print("✓ package written"); sys.exit(0)
    if prompt == "nobundle":
        print(json.dumps({"name": "x"})); sys.exit(0)
    if prompt == "badbundle":
        print(json.dumps({"bundle": {"schema_version": "pipeline-export/9"}})); sys.exit(0)
    if prompt == "slow":
        time.sleep(5)
    print("progress goes to stderr", file=sys.stderr)
    print(json.dumps({"name": "generated-triage", "nodes": 1, "bundle": bundle, "echo": prompt}))
    """
)


MakeClient = Callable[..., TestClient]


@pytest.fixture
def make_client(tmp_path: Path) -> Iterator[Callable[..., TestClient]]:
    script = tmp_path / "fake_generator.py"
    script.write_text(_SCRIPT)
    stack: list[Any] = []

    def _make(command: list[str] | None = None, timeout: float = 30.0) -> TestClient:
        if command is None:
            command = [sys.executable, str(script), json.dumps(BUNDLE)]
        config = EngineConfig(
            db_path=str(tmp_path / f"state{len(stack)}.db"),
            auth_jwt_secret="smoke-test-secret-32-chars-padding",
            pipeline_generator_command=command or None,
            pipeline_generator_timeout_seconds=timeout,
        )
        cm = authed_test_client(create_app(config))
        stack.append(cm)
        return cm.__enter__()

    yield _make
    for cm in reversed(stack):
        cm.__exit__(None, None, None)


def test_status_reports_enabled_only_when_configured(make_client: MakeClient) -> None:
    assert make_client().get("/pipelines/generate").json() == {"enabled": True}
    assert make_client(command=[]).get("/pipelines/generate").json() == {"enabled": False}


def test_unconfigured_engine_answers_503(make_client: MakeClient) -> None:
    res = make_client(command=[]).post("/pipelines/generate", json={"prompt": "triage email"})
    assert res.status_code == 503
    assert "DAP_PIPELINE_GENERATOR_COMMAND" in res.json()["detail"]


def test_generated_bundle_round_trips_through_import(make_client: MakeClient) -> None:
    client = make_client()
    res = client.post("/pipelines/generate", json={"prompt": "triage support email"})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["name"] == "generated-triage" and body["nodes"] == 1
    assert body["bundle"] == BUNDLE  # lossless: _comment and all

    imported = client.post("/pipelines/import", json=body["bundle"])
    assert imported.status_code == 201, imported.text
    assert imported.json()["name"] == "Generated Triage"


def test_prompt_is_passed_as_one_argv_element_without_a_shell(
    make_client: MakeClient, tmp_path: Path
) -> None:
    marker = tmp_path / "pwned"
    prompt = f"x; touch {marker} $(touch {marker})"
    client = make_client()
    res = client.post("/pipelines/generate", json={"prompt": prompt})
    assert res.status_code == 200, res.text
    assert not marker.exists()


@pytest.mark.parametrize(
    ("prompt", "status", "needle"),
    [
        ("refuse", 422, "no valid spec"),
        ("crash", 502, "exit 1"),
        ("noise", 502, "not JSON"),
        ("nobundle", 502, "no 'bundle'"),
        ("badbundle", 502, "invalid bundle"),
    ],
)
def test_generator_failures_map_to_clear_errors(
    make_client: MakeClient, prompt: str, status: int, needle: str
) -> None:
    res = make_client().post("/pipelines/generate", json={"prompt": prompt})
    assert res.status_code == status, res.text
    assert needle in res.json()["detail"]


def test_timeout_answers_504(make_client: MakeClient) -> None:
    res = make_client(timeout=0.5).post("/pipelines/generate", json={"prompt": "slow"})
    assert res.status_code == 504


def test_missing_command_answers_502(make_client: MakeClient, tmp_path: Path) -> None:
    res = make_client(command=[str(tmp_path / "no-such-generator")]).post(
        "/pipelines/generate", json={"prompt": "x"}
    )
    assert res.status_code == 502 and "could not start" in res.json()["detail"]


@pytest.mark.parametrize("prompt", ["", "x" * 4001])
def test_prompt_length_is_bounded(make_client: MakeClient, prompt: str) -> None:
    assert make_client().post("/pipelines/generate", json={"prompt": prompt}).status_code == 422


def test_generation_requires_login(tmp_path: Path) -> None:
    config = EngineConfig(
        db_path=str(tmp_path / "anon.db"),
        auth_jwt_secret="smoke-test-secret-32-chars-padding",
        pipeline_generator_command=["true"],
    )
    with TestClient(create_app(config)) as anon:
        assert anon.post("/pipelines/generate", json={"prompt": "x"}).status_code == 401
        assert anon.get("/pipelines/generate").status_code == 401


# ---------------------------------------------------------------------------
# /pipelines/generate/{check,rules,examples}: operator-configured callables
# (cortex/pipelines/box.py on the private instance; fakes here).
# ---------------------------------------------------------------------------

_BOX_MODULE = textwrap.dedent(
    """
    import time

    CALLS = {"check": 0, "rules": 0, "examples": 0}

    def check(prompt):
        CALLS["check"] += 1
        if prompt == "boom":
            raise ValueError("catalog unreadable")
        if prompt == "slow":
            time.sleep(4)
        viable = prompt != "make me coffee"
        return {
            "viable": viable,
            "rule_id": None if viable else "no-physical-world",
            "reason": {"es": "r", "en": "r", "pl": "r"},
            "missing": [] if viable else ["a software target"],
            "would_need": {"es": "", "en": "", "pl": ""},
            "decided_by": "rules",
            "catalog_version": "2026-11-29",
        }

    def rules():
        CALLS["rules"] += 1
        return [{"id": "no-physical-world", "text": {"en": "software only"}}]

    def examples(n=3):
        CALLS["examples"] += 1
        return [{"prompt": f"example {i}"} for i in range(n)]

    def broken_rules():
        raise RuntimeError("nope")
    """
)

_CHECK_BODY = {"prompt": "triage support email"}


@pytest.fixture
def box_module(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A uniquely-named importable module holding the fake box callables."""
    name = f"fake_box_{tmp_path.name.replace('-', '_')}"
    (tmp_path / f"{name}.py").write_text(_BOX_MODULE)
    monkeypatch.syspath_prepend(str(tmp_path))
    return name


@pytest.fixture
def make_box_client(tmp_path: Path, box_module: str) -> Iterator[Callable[..., TestClient]]:
    stack: list[Any] = []

    def _make(*, configured: bool = True, **overrides: str | None) -> TestClient:
        refs: dict[str, str | None] = (
            {
                "pipeline_generator_check": f"{box_module}:check",
                "pipeline_generator_rules": f"{box_module}:rules",
                "pipeline_generator_examples": f"{box_module}:examples",
            }
            if configured
            else {}
        )
        refs.update(overrides)
        config = EngineConfig(
            db_path=str(tmp_path / f"box{len(stack)}.db"),
            auth_jwt_secret="smoke-test-secret-32-chars-padding",
            **refs,  # type: ignore[arg-type]
        )
        cm = authed_test_client(create_app(config))
        stack.append(cm)
        return cm.__enter__()

    yield _make
    for cm in reversed(stack):
        cm.__exit__(None, None, None)


def test_check_returns_the_callable_dict_verbatim(make_box_client: MakeClient) -> None:
    client = make_box_client()
    res = client.post("/pipelines/generate/check", json=_CHECK_BODY)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["viable"] is True and body["catalog_version"] == "2026-11-29"
    refused = client.post("/pipelines/generate/check", json={"prompt": "make me coffee"}).json()
    assert refused["viable"] is False and refused["rule_id"] == "no-physical-world"


def test_rules_and_examples_return_lists(make_box_client: MakeClient) -> None:
    client = make_box_client()
    rules = client.get("/pipelines/generate/rules")
    assert rules.status_code == 200, rules.text
    assert rules.json() == [{"id": "no-physical-world", "text": {"en": "software only"}}]
    examples = client.get("/pipelines/generate/examples")
    assert examples.status_code == 200, examples.text
    assert [e["prompt"] for e in examples.json()] == ["example 0", "example 1", "example 2"]
    assert len(client.get("/pipelines/generate/examples?n=5").json()) == 5


@pytest.mark.parametrize("n", [0, 26])
def test_examples_n_is_bounded(make_box_client: MakeClient, n: int) -> None:
    assert make_box_client().get(f"/pipelines/generate/examples?n={n}").status_code == 422


@pytest.mark.parametrize("prompt", ["", "x" * 4001], ids=["empty", "too-long"])
def test_check_prompt_length_is_bounded(make_box_client: MakeClient, prompt: str) -> None:
    res = make_box_client().post("/pipelines/generate/check", json={"prompt": prompt})
    assert res.status_code == 422


def test_rules_and_examples_are_cached(make_box_client: MakeClient, box_module: str) -> None:
    import importlib

    client = make_box_client()
    for _ in range(3):
        assert client.get("/pipelines/generate/rules").status_code == 200
        assert client.get("/pipelines/generate/examples?n=2").status_code == 200
    calls = importlib.import_module(box_module).CALLS
    assert calls["rules"] == 1 and calls["examples"] == 1


def test_unconfigured_answers_503_and_status_is_unchanged(make_box_client: MakeClient) -> None:
    client = make_box_client(configured=False)
    assert client.post("/pipelines/generate/check", json=_CHECK_BODY).status_code == 503
    assert client.get("/pipelines/generate/rules").status_code == 503
    res = client.get("/pipelines/generate/examples")
    assert res.status_code == 503
    assert "DAP_PIPELINE_GENERATOR_EXAMPLES" in res.json()["detail"]
    assert client.get("/pipelines/generate").json() == {"enabled": False}


def test_callable_raising_answers_502(make_box_client: MakeClient, box_module: str) -> None:
    client = make_box_client(pipeline_generator_rules=f"{box_module}:broken_rules")
    res = client.get("/pipelines/generate/rules")
    assert res.status_code == 502 and "RuntimeError" in res.json()["detail"]
    res = client.post("/pipelines/generate/check", json={"prompt": "boom"})
    assert res.status_code == 502 and "ValueError" in res.json()["detail"]


def test_unimportable_callable_answers_502(make_box_client: MakeClient) -> None:
    client = make_box_client(pipeline_generator_check="no_such_module_xyz:check")
    res = client.post("/pipelines/generate/check", json=_CHECK_BODY)
    assert res.status_code == 502


def test_slow_check_answers_504(make_box_client: MakeClient) -> None:
    res = make_box_client().post("/pipelines/generate/check", json={"prompt": "slow"})
    assert res.status_code == 504


async def test_check_never_runs_generator_and_audits_without_prompt(
    make_box_client: MakeClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dap_engine.api import pipelines as pipelines_api
    from dap_engine.persistence.models import AuditLogORM
    from sqlalchemy import select

    calls: list[Any] = []
    monkeypatch.setattr(pipelines_api, "run_generator", lambda *a, **k: calls.append(a))
    client = make_box_client()
    secret_prompt = "triage the secret support inbox"
    assert (
        client.post("/pipelines/generate/check", json={"prompt": secret_prompt}).status_code == 200
    )
    assert calls == []

    factory = client.app.state.async_session_factory  # type: ignore[attr-defined]
    async with factory() as session:
        rows = (await session.execute(select(AuditLogORM))).scalars().all()
    types = [r.event_type for r in rows]
    assert "pipeline.generated" not in types
    checked = [r for r in rows if r.event_type == "pipeline.generate_checked"]
    assert len(checked) == 1
    assert checked[0].event_data == {"viable": True, "rule_id": None}
    assert secret_prompt not in json.dumps(checked[0].event_data)


def test_box_routes_require_login(tmp_path: Path) -> None:
    config = EngineConfig(
        db_path=str(tmp_path / "anon-box.db"),
        auth_jwt_secret="smoke-test-secret-32-chars-padding",
    )
    with TestClient(create_app(config)) as anon:
        assert anon.post("/pipelines/generate/check", json=_CHECK_BODY).status_code == 401
        assert anon.get("/pipelines/generate/rules").status_code == 401
        assert anon.get("/pipelines/generate/examples").status_code == 401

"""``DELETE /users/me``: a user hard-deletes their own account (#1093).

A user owning agents, a pipeline, a project, an API token and a run paused at
the example bundle's ``gate`` deletes itself. Afterwards no row (outside the
append-only ``audit_log``) references the id, and another user's rows are
untouched.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from dap_engine.persistence.models import (
    AgentORM,
    ApiTokenORM,
    AuditLogORM,
    BatchRunORM,
    InteractionLogORM,
    PipelineORM,
    ProjectORM,
    RunORM,
    UserORM,
)
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from tests.smoke._auth import register_and_login
from tests.smoke.conftest import wait_for_status

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_DIR = REPO_ROOT / "examples" / "python-func-pipeline"
BUNDLE = json.loads((EXAMPLE_DIR / "example.pipeline-bundle.json").read_text())

OWNED_MODELS: tuple[Any, ...] = (
    AgentORM,
    PipelineORM,
    ProjectORM,
    RunORM,
    BatchRunORM,
    ApiTokenORM,
    InteractionLogORM,
)


@pytest.fixture(autouse=True)
def _example_on_path() -> Iterator[None]:
    """Make ``examplepipe`` importable (what the editable install does)."""
    sys.path.insert(0, str(EXAMPLE_DIR))
    try:
        yield
    finally:
        sys.path.remove(str(EXAMPLE_DIR))
        for name in [m for m in sys.modules if m == "examplepipe" or m.startswith("examplepipe.")]:
            del sys.modules[name]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _me(client: TestClient, headers: dict[str, str]) -> uuid.UUID:
    resp = client.get("/users/me", headers=headers)
    assert resp.status_code == 200, resp.text
    return uuid.UUID(resp.json()["id"])


def _populate(client: TestClient, headers: dict[str, str]) -> str:
    """Give the caller a project, an API token, the example bundle and a paused run."""
    project = client.post("/projects", json={"name": f"p-{uuid.uuid4().hex[:6]}"}, headers=headers)
    assert project.status_code == 201, project.text
    token = client.post("/auth/api-tokens", json={"name": "cli"}, headers=headers)
    assert token.status_code == 201, token.text
    imported = client.post("/pipelines/import", json=BUNDLE, headers=headers)
    assert imported.status_code == 201, imported.text
    run = client.post(
        "/runs",
        json={"pipeline_id": imported.json()["id"], "project_id": project.json()["id"]},
        headers=headers,
    )
    assert run.status_code == 201, run.text
    run_id: str = run.json()["id"]
    client.headers.update(headers)
    try:
        body = wait_for_status(client, run_id, {"paused", "failed", "success"})
    finally:
        client.headers.pop("Authorization", None)
    assert body["final_status"] == "paused", body
    assert body["paused_at_node"] == "gate", body
    return run_id


def _owned_counts(app: Any, user_id: uuid.UUID) -> dict[str, int]:
    async def _do() -> dict[str, int]:
        async with app.state.async_session_factory() as session:
            counts = {
                model.__tablename__: int(
                    await session.scalar(
                        select(func.count()).select_from(model).where(model.user_id == user_id)
                    )
                    or 0
                )
                for model in OWNED_MODELS
            }
            counts["users"] = int(
                await session.scalar(
                    select(func.count()).select_from(UserORM).where(UserORM.id == user_id)  # type: ignore[arg-type]
                )
                or 0
            )
            return counts

    return asyncio.run(_do())


def test_self_delete_removes_every_owned_row_and_spares_others(client: TestClient) -> None:
    alice = _bearer(register_and_login(client, "alice@example.com"))
    bob = _bearer(register_and_login(client, "bob@example.com"))
    alice_id, bob_id = _me(client, alice), _me(client, bob)
    _populate(client, alice)
    _populate(client, bob)

    before_alice = _owned_counts(client.app, alice_id)
    assert before_alice["agents"] >= 3 and before_alice["pipelines"] == 1
    assert before_alice["runs"] == 1 and before_alice["projects"] == 1
    before_bob = _owned_counts(client.app, bob_id)

    resp = client.delete("/users/me", headers=alice)
    assert resp.status_code == 204, resp.text
    assert resp.content == b""

    assert all(n == 0 for n in _owned_counts(client.app, alice_id).values())
    assert _owned_counts(client.app, bob_id) == before_bob

    # The deleted account can no longer authenticate.
    assert client.get("/users/me", headers=alice).status_code == 401

    async def _audit() -> list[AuditLogORM]:
        async with client.app.state.async_session_factory() as session:  # type: ignore[attr-defined]
            return list(
                (
                    await session.scalars(
                        select(AuditLogORM).where(AuditLogORM.event_type == "user.self_deleted")
                    )
                ).all()
            )

    events = asyncio.run(_audit())
    assert len(events) == 1
    assert events[0].user_id == alice_id
    assert events[0].event_data is not None
    assert events[0].event_data["counts"]["runs"] == 1


def test_superuser_cannot_self_delete(client: TestClient) -> None:
    admin = _bearer(register_and_login(client, "root@example.com"))
    admin_id = _me(client, admin)

    async def _promote() -> None:
        async with client.app.state.async_session_factory() as session:  # type: ignore[attr-defined]
            user = await session.get(UserORM, admin_id)
            assert user is not None
            user.is_superuser = True
            await session.commit()

    asyncio.run(_promote())
    assert client.delete("/users/me", headers=admin).status_code == 409
    assert _owned_counts(client.app, admin_id)["users"] == 1


def test_self_delete_requires_auth(client: TestClient) -> None:
    assert client.delete("/users/me").status_code == 401

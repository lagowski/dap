"""``POST /admin/smoke-cleanup``: superuser sweep of release-smoke data (#1093).

Covers: non-superuser → 403; a prefix shorter than 6 characters → 422;
``dry_run`` deletes nothing; orphaned smoke agents (owner row already gone)
are removed; soft-deleted smoke users are matched; non-matching users (a
different prefix, or the right prefix on a real domain) are untouched; a
service-account API token works.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

from dap_engine.persistence.models import AgentORM, AuditLogORM, PipelineORM, UserORM
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select

from tests.smoke._auth import register_and_login

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE = json.loads(
    (REPO_ROOT / "examples" / "python-func-pipeline" / "example.pipeline-bundle.json").read_text()
)
SWEEP = "/admin/smoke-cleanup"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _user_with_bundle(client: TestClient, email: str) -> tuple[uuid.UUID, dict[str, str]]:
    headers = _bearer(register_and_login(client, email))
    imported = client.post("/pipelines/import", json=BUNDLE, headers=headers)
    assert imported.status_code == 201, imported.text
    me = client.get("/users/me", headers=headers)
    assert me.status_code == 200, me.text
    return uuid.UUID(me.json()["id"]), headers


def _run(app: Any, coro_fn: Any) -> Any:
    async def _do() -> Any:
        async with app.state.async_session_factory() as session:
            result = await coro_fn(session)
            await session.commit()
            return result

    return asyncio.run(_do())


def _admin(client: TestClient) -> dict[str, str]:
    headers = _bearer(register_and_login(client, "root@local.dev"))

    async def _promote(session: Any) -> None:
        query = select(UserORM).where(UserORM.email == "root@local.dev")  # type: ignore[arg-type]
        user = (await session.scalars(query)).unique().one()
        user.is_superuser = True

    _run(client.app, _promote)
    return headers


def _count(app: Any, model: Any, user_id: uuid.UUID) -> int:
    column: Any = model.id if model is UserORM else model.user_id

    async def _do(session: Any) -> int:
        return int(
            await session.scalar(select(func.count()).select_from(model).where(column == user_id))
            or 0
        )

    return int(_run(app, _do))


def test_non_superuser_gets_403(client: TestClient) -> None:
    _, headers = _user_with_bundle(client, "dap-smoke-1@example.com")
    resp = client.post(SWEEP, json={"email_prefix": "dap-smoke-", "dry_run": True}, headers=headers)
    assert resp.status_code == 403, resp.text


def test_anonymous_gets_401(client: TestClient) -> None:
    assert client.post(SWEEP, json={"email_prefix": "dap-smoke-"}).status_code == 401


def test_short_prefix_gets_422(client: TestClient) -> None:
    admin = _admin(client)
    resp = client.post(SWEEP, json={"email_prefix": "dap-s", "dry_run": True}, headers=admin)
    assert resp.status_code == 422, resp.text


def test_dry_run_counts_and_deletes_nothing(client: TestClient) -> None:
    admin = _admin(client)
    smoke_id, _ = _user_with_bundle(client, "dap-smoke-2@example.com")
    agents_before = _count(client.app, AgentORM, smoke_id)

    resp = client.post(SWEEP, json={"email_prefix": "dap-smoke-", "dry_run": True}, headers=admin)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["dry_run"] is True
    assert body["counts"]["users"] == 1
    assert body["counts"]["agents"] == agents_before >= 3
    assert body["counts"]["pipelines"] == 1

    assert _count(client.app, UserORM, smoke_id) == 1
    assert _count(client.app, AgentORM, smoke_id) == agents_before


def test_sweep_removes_smoke_users_and_orphans_and_spares_the_rest(client: TestClient) -> None:
    admin = _admin(client)
    smoke_id, _ = _user_with_bundle(client, "dap-smoke-3@example.com")
    soft_id, _ = _user_with_bundle(client, "dap-smoke-soft@example.com")
    orphan_owner, _ = _user_with_bundle(client, "dap-smoke-gone@example.com")
    other_prefix, _ = _user_with_bundle(client, "alice@example.com")
    real_domain, _ = _user_with_bundle(client, "dap-smoke-real@local.dev")

    # A soft-deleted smoke user (fastapi-users DELETE /users/{id} soft-deletes).
    async def _soft_delete(session: Any) -> None:
        user = await session.get(UserORM, soft_id)
        user.is_active = False

    _run(client.app, _soft_delete)

    # The owner was deleted before its agents: the agents are now orphans.
    async def _drop_owner(session: Any) -> None:
        await session.execute(delete(UserORM).where(UserORM.id == orphan_owner))  # type: ignore[arg-type]

    _run(client.app, _drop_owner)
    assert _count(client.app, AgentORM, orphan_owner) >= 3

    spared = {
        uid: (_count(client.app, AgentORM, uid), _count(client.app, PipelineORM, uid))
        for uid in (other_prefix, real_domain)
    }

    # A service account authenticates with an API token, not a JWT.
    token = client.post("/auth/api-tokens", json={"name": "smoke-sweep"}, headers=admin)
    assert token.status_code == 201, token.text
    service = _bearer(token.json()["token"])

    resp = client.post(
        SWEEP, json={"email_prefix": "dap-smoke-", "dry_run": False}, headers=service
    )
    assert resp.status_code == 200, resp.text
    counts = resp.json()["counts"]
    assert counts["users"] == 2
    assert counts["pipelines"] == 3

    for uid in (smoke_id, soft_id, orphan_owner):
        assert _count(client.app, UserORM, uid) == 0
        assert _count(client.app, AgentORM, uid) == 0
        assert _count(client.app, PipelineORM, uid) == 0
    for uid, (agents, pipelines) in spared.items():
        assert _count(client.app, UserORM, uid) == 1
        assert _count(client.app, AgentORM, uid) == agents
        assert _count(client.app, PipelineORM, uid) == pipelines
    assert client.get("/users/me", headers=admin).status_code == 200

    async def _audit(session: Any) -> int:
        return int(
            await session.scalar(
                select(func.count())
                .select_from(AuditLogORM)
                .where(AuditLogORM.event_type == "admin.smoke_cleanup")
            )
            or 0
        )

    assert _run(client.app, _audit) == 1

    # A second sweep finds nothing left.
    again = client.post(SWEEP, json={"email_prefix": "dap-smoke-", "dry_run": True}, headers=admin)
    assert again.status_code == 200
    assert sum(again.json()["counts"].values()) == 0

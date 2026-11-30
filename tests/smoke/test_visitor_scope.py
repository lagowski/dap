"""Public visitor scope (#1096): visitor A never sees visitor B's pipelines or runs."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from dap_engine.persistence.models import PipelineORM

from tests.smoke._visitor import VisitorEnv, generate_and_import, visitor, visitor_env

A = visitor("visitor-a")
B = visitor("visitor-b")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[VisitorEnv]:
    yield from visitor_env(tmp_path)


def _row(env: VisitorEnv, pipeline_id: str) -> PipelineORM:
    factory = env.client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        row: PipelineORM | None = session.get(PipelineORM, pipeline_id)
        assert row is not None
        session.expunge(row)
        return row


def test_same_prompt_gives_each_visitor_its_own_pipeline(env: VisitorEnv) -> None:
    c = env.client
    a = generate_and_import(c, A)
    b = generate_and_import(c, B)
    assert a["id"] != b["id"]
    assert a["name"] == b["name"]  # same example prompt, still two rows
    assert _row(env, a["id"]).visitor_session == "visitor-a"
    assert _row(env, b["id"]).visitor_session == "visitor-b"

    # A re-generating the same example gets a NEW pipeline, never reuses B's row.
    a2 = generate_and_import(c, A)
    assert a2["id"] not in {a["id"], b["id"]}

    a_list = c.get("/pipelines", headers=A).json()
    assert {p["id"] for p in a_list["items"]} == {a["id"], a2["id"]}
    assert a_list["total"] == 2


def test_other_visitors_pipeline_is_404_never_403(env: VisitorEnv) -> None:
    c = env.client
    b = generate_and_import(c, B)
    pid = b["id"]
    assert c.get(f"/pipelines/{pid}", headers=B).status_code == 200
    for method, path in [
        ("GET", f"/pipelines/{pid}"),
        ("GET", f"/pipelines/{pid}/versions"),
        ("GET", f"/pipelines/{pid}/versions/1"),
        ("GET", f"/pipelines/{pid}/export"),
        ("GET", f"/pipelines/{pid}/usage"),
        ("DELETE", f"/pipelines/{pid}"),
        ("POST", f"/pipelines/{pid}/keep"),
    ]:
        resp = c.request(method, path, headers=A)
        assert resp.status_code == 404, (method, path, resp.status_code, resp.text)
    run = c.post("/runs", json={"pipeline_id": pid}, headers=A)
    assert run.status_code == 404, run.text
    assert c.get(f"/pipelines/{pid}", headers=B).status_code == 200  # untouched


def test_visitor_cannot_see_other_visitors_runs_or_outputs(env: VisitorEnv) -> None:
    c = env.client
    b = generate_and_import(c, B)
    run = c.post("/runs", json={"pipeline_id": b["id"]}, headers=B)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]

    assert c.get(f"/runs/{run_id}", headers=B).status_code == 200
    b_runs = c.get("/runs", headers=B).json()
    assert [r["id"] for r in b_runs["items"]] == [run_id]

    for path in [
        f"/runs/{run_id}",
        f"/runs/{run_id}/state",
        f"/runs/{run_id}/state/history",
        f"/runs/{run_id}/nodes",
        f"/runs/{run_id}/nodes/n1",
        f"/runs/{run_id}/events",
    ]:
        resp = c.get(path, headers=A)
        assert resp.status_code == 404, (path, resp.status_code, resp.text)
    for path in [f"/runs/{run_id}/abort", f"/runs/{run_id}/pause"]:
        assert c.post(path, headers=A).status_code == 404, path
    assert c.delete(f"/runs/{run_id}", headers=A).status_code == 404
    a_runs = c.get("/runs", headers=A).json()
    assert a_runs["items"] == [] and a_runs["total"] == 0
    assert c.get(f"/runs?pipeline_id={b['id']}", headers=A).json()["total"] == 0


def test_pipeline_without_visitor_session_is_invisible_to_visitors(env: VisitorEnv) -> None:
    c = env.client
    plain = generate_and_import(c, {})  # service token, no visitor headers
    assert _row(env, plain["id"]).visitor_session is None
    assert c.get(f"/pipelines/{plain['id']}", headers=A).status_code == 404
    assert c.post("/runs", json={"pipeline_id": plain["id"]}, headers=A).status_code == 404
    assert c.get("/pipelines", headers=A).json()["total"] == 0
    # The unscoped caller still sees it.
    assert c.get(f"/pipelines/{plain['id']}").status_code == 200


def test_visitor_headers_ignored_without_public_service(env: VisitorEnv) -> None:
    c = env.client
    b = generate_and_import(c, B)
    env.set_public_service(False)

    # Same headers, but the token's user is not a public_service account:
    # nothing is scoped, so the import is an ordinary pipeline...
    imp = generate_and_import(c, A)
    row = _row(env, imp["id"])
    assert row.visitor_session is None
    assert row.expires_at is None
    assert row.package_dir is None

    # ...and the call cannot pose as visitor A to get a scoped view: the
    # listing is the plain owner listing, not "only visitor-a's pipelines".
    listing = c.get("/pipelines", headers=A).json()
    assert {p["id"] for p in listing["items"]} == {b["id"], imp["id"]}
    # Keep needs a real visitor scope.
    assert (
        c.post(f"/pipelines/{b['id']}/keep", headers=visitor("visitor-b", "user")).status_code
        == 404
    )

    # Back on: A's scoped view still excludes the unscoped pipeline.
    env.set_public_service(True)
    assert c.get("/pipelines", headers=A).json()["total"] == 0


def test_invalid_visitor_kind_is_422(env: VisitorEnv) -> None:
    resp = env.client.get("/pipelines", headers=visitor("visitor-a", "admin"))
    assert resp.status_code == 422

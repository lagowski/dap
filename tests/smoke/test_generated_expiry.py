"""Expiry, keep and daily cleanup of public generated pipelines (#1096)."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from dap_engine.api.pipeline_generator import generator_out_dir
from dap_engine.persistence.generated_cleanup import (
    CleanupResult,
    is_inside,
    remove_package_dirs,
    run_generated_cleanup,
)
from dap_engine.persistence.models import PipelineORM, PipelineVersionORM, RunORM
from sqlalchemy import func, select

from tests.smoke._visitor import VisitorEnv, generate_and_import, visitor, visitor_env

ANON = visitor("anon-visitor", "anon")
USER = visitor("user-visitor", "user")


@pytest.fixture
def env(tmp_path: Path) -> Iterator[VisitorEnv]:
    yield from visitor_env(tmp_path)


def _row(env: VisitorEnv, pipeline_id: str) -> PipelineORM | None:
    factory = env.client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        row: PipelineORM | None = session.get(PipelineORM, pipeline_id)
        if row is not None:
            session.expunge(row)
        return row


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _count(env: VisitorEnv, model: type, **where: str) -> int:
    factory = env.client.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        stmt = select(func.count()).select_from(model)
        for col, value in where.items():
            stmt = stmt.where(getattr(model, col) == value)
        return int(session.scalar(stmt) or 0)


def test_anon_expires_after_7_days_user_after_30(env: VisitorEnv) -> None:
    anon = _row(env, generate_and_import(env.client, ANON)["id"])
    user = _row(env, generate_and_import(env.client, USER)["id"])
    plain = _row(env, generate_and_import(env.client, {})["id"])
    assert anon is not None and user is not None and plain is not None
    assert anon.expires_at is not None and user.expires_at is not None
    assert _aware(anon.expires_at) - _aware(anon.created_at) == timedelta(days=7)
    assert _aware(user.expires_at) - _aware(user.created_at) == timedelta(days=30)
    assert anon.visitor_kind == "anon" and user.visitor_kind == "user"
    assert not anon.kept and not user.kept
    assert anon.package_dir and Path(anon.package_dir).is_dir()
    assert plain.expires_at is None  # a non-visitor pipeline never expires


def test_keep_clears_expiry_for_user_and_is_403_for_anon(env: VisitorEnv) -> None:
    c = env.client
    user_pid = generate_and_import(c, USER)["id"]
    anon_pid = generate_and_import(c, ANON)["id"]

    refused = c.post(f"/pipelines/{anon_pid}/keep", headers=ANON)
    assert refused.status_code == 403, refused.text
    anon = _row(env, anon_pid)
    assert anon is not None and anon.expires_at is not None and not anon.kept

    kept = c.post(f"/pipelines/{user_pid}/keep", headers=USER)
    assert kept.status_code == 200, kept.text
    assert kept.json() == {"id": user_pid, "kept": True, "expires_at": None}
    row = _row(env, user_pid)
    assert row is not None and row.kept and row.expires_at is None

    # Unscoped (no visitor headers): keep is a visitor-only verb.
    assert c.post(f"/pipelines/{user_pid}/keep").status_code == 404


def test_cleanup_at_t_plus_8_days(env: VisitorEnv, caplog: pytest.LogCaptureFixture) -> None:
    c = env.client
    anon = generate_and_import(c, ANON)
    user = generate_and_import(c, USER)
    kept_anon_session = visitor("kept-visitor", "user")
    kept = generate_and_import(c, kept_anon_session)
    assert c.post(f"/pipelines/{kept['id']}/keep", headers=kept_anon_session).status_code == 200
    plain = generate_and_import(c, {})
    run = c.post("/runs", json={"pipeline_id": anon["id"]}, headers=ANON)
    assert run.status_code == 201, run.text
    run_id = run.json()["id"]
    # Let the run reach a terminal status (the fake bundle's node is instant).
    for _ in range(100):
        if c.get(f"/runs/{run_id}").json()["final_status"] in {"completed", "failed", "aborted"}:
            break
        time.sleep(0.05)
    assert _count(env, RunORM, pipeline_id=anon["id"]) == 1

    created = _row(env, anon["id"])
    assert created is not None
    now = _aware(created.created_at) + timedelta(days=8)
    with caplog.at_level(logging.INFO, logger="dap.engine.generated_cleanup"):
        result = run_generated_cleanup(
            c.app.state.session_factory,  # type: ignore[attr-defined]
            out_dir=env.out_dir,
            now=now,
        )

    assert (result.pipelines, result.runs, result.package_dirs) == (1, 1, 1)
    assert _row(env, anon["id"]) is None
    assert _count(env, PipelineVersionORM, pipeline_id=anon["id"]) == 0
    assert _count(env, RunORM, pipeline_id=anon["id"]) == 0
    assert c.get(f"/runs/{run_id}").status_code == 404
    assert not Path(anon["package_dir"]).exists()
    for survivor in (user, kept, plain):
        assert _row(env, survivor["id"]) is not None
        assert Path(survivor["package_dir"]).is_dir()
    assert "generated_cleanup deleted=1 pipelines, 1 runs, 1 package dirs" in caplog.text

    # Day 31: the user pipeline goes too; kept and non-visitor ones never do.
    later = run_generated_cleanup(
        c.app.state.session_factory,  # type: ignore[attr-defined]
        out_dir=env.out_dir,
        now=now + timedelta(days=365 * 10),
    )
    assert later.pipelines == 1
    assert _row(env, user["id"]) is None
    assert _row(env, kept["id"]) is not None
    assert _row(env, plain["id"]) is not None


def test_thousand_anon_pipelines_leave_nothing(env: VisitorEnv) -> None:
    factory = env.client.app.state.session_factory  # type: ignore[attr-defined]
    created = datetime(2026, 1, 1, tzinfo=UTC)
    dirs: list[Path] = []
    with factory() as session:
        for i in range(1000):
            pkg = env.out_dir / f"bulk-{i:04d}"
            pkg.mkdir()
            (pkg / "pipeline.json").write_text("{}")
            dirs.append(pkg)
            session.add(
                PipelineORM(
                    id=str(uuid.uuid4()),
                    name=f"bulk-{i}",
                    current_version=1,
                    created_at=created,
                    updated_at=created,
                    visitor_session=f"anon-{i}",
                    visitor_kind="anon",
                    expires_at=created + timedelta(days=7),
                    kept=False,
                    package_dir=str(pkg),
                )
            )
        session.commit()
    assert _count(env, PipelineORM) == 1000

    result = run_generated_cleanup(factory, out_dir=env.out_dir, now=created + timedelta(days=8))
    assert result.pipelines == 1000
    assert result.package_dirs == 1000
    assert _count(env, PipelineORM) == 0
    assert not any(d.exists() for d in dirs)
    assert list(env.out_dir.iterdir()) == []


def test_non_visitor_pipeline_is_never_deleted(env: VisitorEnv) -> None:
    factory = env.client.app.state.session_factory  # type: ignore[attr-defined]
    plain = generate_and_import(env.client, {})
    # Even a stray expires_at on a pipeline WITHOUT a visitor session is ignored.
    with factory() as session:
        row = session.get(PipelineORM, plain["id"])
        assert row is not None
        row.expires_at = datetime(2000, 1, 1, tzinfo=UTC)
        session.commit()
    result = run_generated_cleanup(
        factory, out_dir=env.out_dir, now=datetime.now(UTC) + timedelta(days=3650)
    )
    assert result.pipelines == 0
    assert _row(env, plain["id"]) is not None


def test_cleanup_refuses_package_path_outside_out_dir(
    env: VisitorEnv, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    c = env.client
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep.txt").write_text("do not delete")
    # The front-end (or an attacker on it) names a dir outside the out dir.
    gen = c.post("/pipelines/generate", json={"prompt": "x"}, headers=ANON).json()
    imp = c.post(
        "/pipelines/import",
        json=gen["bundle"],
        headers={**ANON, "X-DAP-Package-Dir": str(outside)},
    )
    assert imp.status_code == 201, imp.text
    escape = generate_and_import(c, ANON)
    traversal = str(env.out_dir / ".." / "precious")
    factory = c.app.state.session_factory  # type: ignore[attr-defined]
    with factory() as session:
        row = session.get(PipelineORM, escape["id"])
        assert row is not None
        row.package_dir = traversal
        session.commit()

    with caplog.at_level(logging.WARNING, logger="dap.engine.generated_cleanup"):
        result = run_generated_cleanup(
            factory, out_dir=env.out_dir, now=datetime.now(UTC) + timedelta(days=8)
        )
    assert result.pipelines == 2  # the rows still expire...
    assert result.package_dirs == 0  # ...but nothing outside the out dir is touched
    assert sorted(result.refused_dirs) == sorted([str(outside), traversal])
    assert (outside / "keep.txt").read_text() == "do not delete"
    assert "refused package dir outside the generator out dir" in caplog.text


def test_remove_package_dirs_without_out_dir_refuses_everything(tmp_path: Path) -> None:
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    result = CleanupResult()
    remove_package_dirs([str(pkg)], None, result)
    assert pkg.is_dir() and result.refused_dirs == [str(pkg)] and result.package_dirs == 0


def test_is_inside(tmp_path: Path) -> None:
    root = tmp_path / "out"
    (root / "a").mkdir(parents=True)
    assert is_inside(root / "a", root)
    assert not is_inside(root, root)  # never the out dir itself
    assert not is_inside(tmp_path, root)
    assert not is_inside(root / ".." / "out2", root)
    link = root / "link"
    link.symlink_to(tmp_path)
    assert not is_inside(link, root)  # a symlink escaping the root resolves outside


def test_generator_out_dir(tmp_path: Path) -> None:
    assert generator_out_dir(None) is None
    assert generator_out_dir(["cortex", "pipeline", "new", "--json"]) is None
    assert generator_out_dir(["cortex", "--out", str(tmp_path)]) == tmp_path.resolve()
    assert generator_out_dir(["cortex", f"--out={tmp_path}"]) == tmp_path.resolve()

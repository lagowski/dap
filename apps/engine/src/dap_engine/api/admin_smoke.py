"""Deterministic cleanup of release-smoke data through the API (#1093).

Two callers share :func:`purge_owned_rows`:

* ``DELETE /users/me`` (``auth/admin_users_routes.py``): a user hard-deletes
  their own account and everything they own.
* ``POST /admin/smoke-cleanup`` (this module, superuser only): removes the
  throwaway users a release smoke test registers (``<prefix>…@example.com``)
  plus every row whose owner is already gone (orphans), so a smoke run that
  died half-way can still be swept without database access.

Rows are removed children-first, so the order is FK-safe on PostgreSQL and
on SQLite alike: run children → runs → batch runs → pipeline versions →
pipelines → agent versions → agents → projects → API tokens → OAuth
accounts → interaction log → users. ``audit_log`` is append-only and keeps
its ``user_id`` on purpose (audit integrity over referential cleanliness).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import ColumnElement, and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from dap_engine.api.deps import get_run_registry, get_session
from dap_engine.auth.audit import record_audit_event
from dap_engine.auth.users import current_active_user
from dap_engine.domain.run_state_machine import ABORTABLE_STATUSES
from dap_engine.execution import RunRegistry
from dap_engine.persistence import repository as repo
from dap_engine.persistence.generated_cleanup import delete_run_checkpoints
from dap_engine.persistence.models import (
    AgentORM,
    AgentVersionORM,
    ApiTokenORM,
    BatchRunORM,
    InteractionLogORM,
    NodeExecutionLogORM,
    NodeOutputChunkORM,
    OAuthAccountORM,
    PipelineORM,
    PipelineVersionORM,
    ProjectORM,
    RunORM,
    StateSnapshotORM,
    UserORM,
)

logger = logging.getLogger("dap.engine.smoke_cleanup")

router = APIRouter(prefix="/admin", tags=["admin"])

#: Only throwaway addresses on the reserved ``example.com`` domain match.
SMOKE_EMAIL_DOMAIN = "@example.com"
#: A shorter prefix could match real accounts by accident (``d`` …).
MIN_PREFIX_LENGTH = 6

#: Table names in deletion order; also the key order of every count dict.
PURGE_TABLES: tuple[str, ...] = (
    "node_output_chunks",
    "node_execution_logs",
    "state_snapshots",
    "runs",
    "batch_runs",
    "pipeline_versions",
    "pipelines",
    "agent_versions",
    "agents",
    "projects",
    "api_tokens",
    "oauth_accounts",
    "interaction_log",
    "users",
)

_CHUNK = 500


def _chunks[T](items: Sequence[T]) -> Iterator[Sequence[T]]:
    for i in range(0, len(items), _CHUNK):
        yield items[i : i + _CHUNK]


def _owned(
    column: Any, user_ids: Sequence[uuid.UUID], include_orphans: bool
) -> ColumnElement[bool]:
    """``column`` belongs to one of ``user_ids`` (or, optionally, to no existing user)."""
    clauses: list[ColumnElement[bool]] = []
    if user_ids:
        clauses.append(column.in_(list(user_ids)))
    if include_orphans:
        users = select(UserORM.id)  # type: ignore[call-overload]
        clauses.append(and_(column.is_not(None), column.notin_(users)))
    if not clauses:
        return and_(column.is_(None), column.is_not(None))  # matches nothing
    return or_(*clauses)


def _ids(session: Session, id_column: Any, owner: ColumnElement[bool]) -> list[Any]:
    return list(session.scalars(select(id_column).where(owner)))


def _count(session: Session, model: Any, where: ColumnElement[bool]) -> int:
    return int(session.scalar(select(func.count()).select_from(model).where(where)) or 0)


def _count_in(session: Session, model: Any, column: Any, ids: Sequence[Any]) -> int:
    return sum(_count(session, model, column.in_(chunk)) for chunk in _chunks(ids))


def _delete_in(session: Session, model: Any, column: Any, ids: Sequence[Any]) -> None:
    for chunk in _chunks(ids):
        session.execute(delete(model).where(column.in_(chunk)))


def active_run_ids(
    session: Session, user_ids: Sequence[uuid.UUID], *, include_orphans: bool = False
) -> list[str]:
    """Ids of runs owned by ``user_ids`` that are still running or paused."""
    return list(
        session.scalars(
            select(RunORM.id).where(
                _owned(RunORM.user_id, user_ids, include_orphans),
                RunORM.final_status.in_(sorted(ABORTABLE_STATUSES)),
            )
        )
    )


def purge_owned_rows(
    session: Session,
    user_ids: Sequence[uuid.UUID],
    *,
    include_orphans: bool = False,
    dry_run: bool = False,
) -> tuple[dict[str, int], list[str]]:
    """Hard-delete every row owned by ``user_ids``, then the users themselves.

    With ``include_orphans`` it also removes rows whose ``user_id`` is set but
    points at no row in ``users``. ``dry_run`` only counts. Returns the counts
    per table (keys in :data:`PURGE_TABLES` order) and the deleted run ids, so
    the caller can drop their LangGraph checkpoints after the commit. The
    caller owns the transaction (nothing is committed here).
    """
    counts = dict.fromkeys(PURGE_TABLES, 0)

    run_ids = _ids(session, RunORM.id, _owned(RunORM.user_id, user_ids, include_orphans))
    batch_ids = _ids(
        session, BatchRunORM.id, _owned(BatchRunORM.user_id, user_ids, include_orphans)
    )
    pipeline_ids = _ids(
        session, PipelineORM.id, _owned(PipelineORM.user_id, user_ids, include_orphans)
    )
    agent_ids = _ids(session, AgentORM.id, _owned(AgentORM.user_id, user_ids, include_orphans))
    project_ids = _ids(
        session, ProjectORM.id, _owned(ProjectORM.user_id, user_ids, include_orphans)
    )
    token_where = _owned(ApiTokenORM.user_id, user_ids, include_orphans)
    oauth_where = _owned(OAuthAccountORM.user_id, user_ids, include_orphans)
    interaction_where = _owned(InteractionLogORM.user_id, user_ids, include_orphans)
    user_id_list = list(user_ids)

    counts["node_output_chunks"] = _count_in(
        session, NodeOutputChunkORM, NodeOutputChunkORM.run_id, run_ids
    )
    counts["node_execution_logs"] = _count_in(
        session, NodeExecutionLogORM, NodeExecutionLogORM.run_id, run_ids
    )
    counts["state_snapshots"] = _count_in(
        session, StateSnapshotORM, StateSnapshotORM.run_id, run_ids
    )
    counts["runs"] = len(run_ids)
    counts["batch_runs"] = len(batch_ids)
    counts["pipeline_versions"] = _count_in(
        session, PipelineVersionORM, PipelineVersionORM.pipeline_id, pipeline_ids
    )
    counts["pipelines"] = len(pipeline_ids)
    counts["agent_versions"] = _count_in(
        session, AgentVersionORM, AgentVersionORM.agent_id, agent_ids
    )
    counts["agents"] = len(agent_ids)
    counts["projects"] = len(project_ids)
    counts["api_tokens"] = _count(session, ApiTokenORM, token_where)
    counts["oauth_accounts"] = _count(session, OAuthAccountORM, oauth_where)
    counts["interaction_log"] = _count(session, InteractionLogORM, interaction_where)
    counts["users"] = _count_in(session, UserORM, UserORM.id, user_id_list)

    if dry_run:
        return counts, []

    _delete_in(session, NodeOutputChunkORM, NodeOutputChunkORM.run_id, run_ids)
    _delete_in(session, NodeExecutionLogORM, NodeExecutionLogORM.run_id, run_ids)
    _delete_in(session, StateSnapshotORM, StateSnapshotORM.run_id, run_ids)
    _delete_in(session, RunORM, RunORM.id, run_ids)
    _delete_in(session, BatchRunORM, BatchRunORM.id, batch_ids)
    _delete_in(session, PipelineVersionORM, PipelineVersionORM.pipeline_id, pipeline_ids)
    _delete_in(session, PipelineORM, PipelineORM.id, pipeline_ids)
    _delete_in(session, AgentVersionORM, AgentVersionORM.agent_id, agent_ids)
    _delete_in(session, AgentORM, AgentORM.id, agent_ids)
    # Another user's run or batch may still point at a project being removed:
    # detach it (project_id is nullable) instead of deleting foreign rows.
    for chunk in _chunks(project_ids):
        session.execute(update(RunORM).where(RunORM.project_id.in_(chunk)).values(project_id=None))
        session.execute(
            update(BatchRunORM).where(BatchRunORM.project_id.in_(chunk)).values(project_id=None)
        )
    _delete_in(session, ProjectORM, ProjectORM.id, project_ids)
    session.execute(delete(ApiTokenORM).where(token_where))
    session.execute(delete(OAuthAccountORM).where(oauth_where))
    session.execute(delete(InteractionLogORM).where(interaction_where))
    _delete_in(session, UserORM, UserORM.id, user_id_list)
    session.flush()
    return counts, run_ids


async def abort_active_runs(
    session: Session, run_registry: RunRegistry, run_ids: Sequence[str]
) -> None:
    """Abort running/paused runs before their rows are deleted (same as ``/abort``)."""
    for run_id in run_ids:
        cancelled = await run_registry.abort(run_id)
        if not cancelled:
            repo.finalize_run(session, run_id, final_status="aborted")
    session.expire_all()


async def drop_checkpoints(request: Request, run_ids: Sequence[str]) -> None:
    """Best-effort removal of the deleted runs' LangGraph checkpoints."""
    await delete_run_checkpoints(getattr(request.app.state, "checkpointer", None), run_ids)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class SmokeCleanupRequest(BaseModel):
    """Body of ``POST /admin/smoke-cleanup``."""

    email_prefix: str = Field(
        min_length=MIN_PREFIX_LENGTH,
        description=(
            "Users whose email starts with this prefix AND ends in @example.com are "
            "removed with everything they own. At least 6 characters."
        ),
        examples=["dap-smoke-"],
    )
    dry_run: bool = Field(default=True, description="Count only; delete nothing.")


class SmokeCleanupResponse(BaseModel):
    """Rows removed (or, with ``dry_run``, that would be removed) per table."""

    dry_run: bool
    counts: dict[str, int]


def require_superuser_403(user: UserORM = Depends(current_active_user)) -> UserORM:
    """Superuser gate that answers ``403`` (the sweep is a documented admin tool)."""
    if not user.is_superuser:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Superuser required")
    return user


@router.post(
    "/smoke-cleanup",
    response_model=SmokeCleanupResponse,
    summary="Remove release-smoke users and orphaned rows (superuser only)",
)
async def smoke_cleanup(
    payload: SmokeCleanupRequest,
    request: Request,
    session: Session = Depends(get_session),
    run_registry: RunRegistry = Depends(get_run_registry),
    user: UserORM = Depends(require_superuser_403),
) -> SmokeCleanupResponse:
    """Sweep throwaway smoke users (``<prefix>…@example.com``) and orphans.

    Superusers are never matched, so the caller (or any other admin) can't be
    swept by a careless prefix. Active runs of the matched users are aborted
    first. Accepts an API token, so a service account can run it from CI.
    """
    pattern = f"{_escape_like(payload.email_prefix)}%{SMOKE_EMAIL_DOMAIN}"
    user_ids = list(
        session.scalars(
            select(UserORM.id).where(  # type: ignore[call-overload]
                UserORM.email.like(pattern, escape="\\"),  # type: ignore[attr-defined]
                UserORM.is_superuser.is_(False),  # type: ignore[attr-defined]
            )
        )
    )
    if not payload.dry_run:
        await abort_active_runs(
            session, run_registry, active_run_ids(session, user_ids, include_orphans=True)
        )
    counts, run_ids = purge_owned_rows(
        session, user_ids, include_orphans=True, dry_run=payload.dry_run
    )
    if not payload.dry_run:
        record_audit_event(
            session,
            user_id=user.id,
            event_type="admin.smoke_cleanup",
            event_data={"email_prefix": payload.email_prefix, "counts": counts},
        )
        session.commit()
        await drop_checkpoints(request, run_ids)
        logger.info("smoke_cleanup prefix=%s counts=%s", payload.email_prefix, counts)
    return SmokeCleanupResponse(dry_run=payload.dry_run, counts=counts)

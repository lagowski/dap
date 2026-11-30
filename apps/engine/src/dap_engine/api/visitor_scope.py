"""Visitor scope for public generated pipelines (#1096).

A public front-end (labs-hub) calls the engine with ONE service token for all
its visitors. To keep visitor A from ever seeing visitor B's pipelines, runs or
outputs, the front-end sends the visitor's opaque session id on every call:

* ``X-DAP-Visitor: <opaque session id>``
* ``X-DAP-Visitor-Kind: anon | user``

The headers are honoured ONLY when the token's user has ``public_service``
set; from any other caller they are ignored, so nobody can impersonate a
visitor. With a scope in force:

* a pipeline created by generate/import belongs to that session and expires
  (``anon`` after 7 days, ``user`` after 30 days, unless kept);
* list calls return only that session's pipelines and runs;
* any other id (another session's, or a pipeline with no visitor session)
  answers 404, never 403, so existence never leaks.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import ColumnElement, select
from sqlalchemy.orm import Session

from dap_engine.api.deps import get_session
from dap_engine.auth.users import current_active_user
from dap_engine.persistence.models import BatchRunORM, PipelineORM, RunORM, UserORM

VISITOR_HEADER = "X-DAP-Visitor"
VISITOR_KIND_HEADER = "X-DAP-Visitor-Kind"
PACKAGE_DIR_HEADER = "X-DAP-Package-Dir"
VISITOR_SESSION_MAX_CHARS = 255

VisitorKind = Literal["anon", "user"]
EXPIRY: dict[str, timedelta] = {"anon": timedelta(days=7), "user": timedelta(days=30)}


@dataclass(frozen=True)
class VisitorScope:
    session: str
    kind: VisitorKind


def get_visitor_scope(
    request: Request,
    user: UserORM = Depends(current_active_user),
) -> VisitorScope | None:
    """The caller's visitor scope, or ``None`` when the call is not scoped.

    ``None`` whenever the token's user is not a ``public_service`` account,
    whatever headers it sent (they are ignored, not refused).
    """
    if not getattr(user, "public_service", False):
        return None
    raw = request.headers.get(VISITOR_HEADER)
    if raw is None:
        return None
    visitor = raw.strip()
    if not visitor or len(visitor) > VISITOR_SESSION_MAX_CHARS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{VISITOR_HEADER} must be 1-{VISITOR_SESSION_MAX_CHARS} characters",
        )
    kind = (request.headers.get(VISITOR_KIND_HEADER) or "").strip().lower()
    if kind not in EXPIRY:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{VISITOR_KIND_HEADER} must be 'anon' or 'user'",
        )
    return VisitorScope(session=visitor, kind=kind)  # type: ignore[arg-type]


def visitor_pipeline_filter(scope: VisitorScope | None) -> list[ColumnElement[bool]]:
    """WHERE clauses limiting ``pipelines`` to the scope's session (none if unscoped)."""
    if scope is None:
        return []
    return [PipelineORM.visitor_session == scope.session]


def visitor_run_filter(scope: VisitorScope | None) -> list[ColumnElement[bool]]:
    """WHERE clauses limiting ``runs`` to runs of the scope's pipelines."""
    if scope is None:
        return []
    owned = select(PipelineORM.id).where(PipelineORM.visitor_session == scope.session)
    return [RunORM.pipeline_id.in_(owned)]


def _pipeline_visible(session: Session, pipeline_id: str, scope: VisitorScope) -> bool:
    row = session.get(PipelineORM, pipeline_id)
    return row is not None and row.visitor_session == scope.session


def require_pipeline_visible(
    session: Session, pipeline_id: str, scope: VisitorScope | None
) -> None:
    """404 unless an unscoped call, or the pipeline belongs to the scope's session."""
    if scope is not None and not _pipeline_visible(session, pipeline_id, scope):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Pipeline not found: {pipeline_id}",
        )


def require_run_visible(session: Session, run_id: str, scope: VisitorScope | None) -> None:
    """404 unless an unscoped call, or the run's pipeline belongs to the scope's session."""
    if scope is None:
        return
    run = session.get(RunORM, run_id)
    if run is None or not _pipeline_visible(session, run.pipeline_id, scope):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=f"Run not found: {run_id}"
        )


def enforce_visitor_path_scope(
    request: Request,
    session: Session = Depends(get_session),
    scope: VisitorScope | None = Depends(get_visitor_scope),
) -> None:
    """Router-level guard: every ``{pipeline_id}`` / ``{run_id}`` in the path is checked.

    Mounted on the ``/pipelines`` and ``/runs`` routers, so a route added
    later is scoped without having to remember it. Batch runs are not part
    of the public surface: a scoped call to them answers 404.
    """
    if scope is None:
        return
    params = request.path_params
    if "batch_run_id" in params or request.url.path.rstrip("/").endswith("/runs/batch"):
        batch_id = params.get("batch_run_id")
        batch = session.get(BatchRunORM, batch_id) if batch_id else None
        if batch is None or not _pipeline_visible(session, batch.pipeline_id, scope):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    if "pipeline_id" in params:
        require_pipeline_visible(session, str(params["pipeline_id"]), scope)
    if "run_id" in params:
        require_run_visible(session, str(params["run_id"]), scope)


def stamp_visitor_pipeline(
    session: Session,
    pipeline_id: str,
    scope: VisitorScope,
    *,
    package_dir: str | None = None,
    now: datetime | None = None,
) -> PipelineORM:
    """Give a just-created pipeline to the scope's session and set its expiry."""
    row = session.get(PipelineORM, pipeline_id)
    if row is None:  # pragma: no cover - the caller just created it
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pipeline not found")
    created = row.created_at if row.created_at is not None else (now or datetime.now(UTC))
    if created.tzinfo is None:
        created = created.replace(tzinfo=UTC)
    row.visitor_session = scope.session
    row.visitor_kind = scope.kind
    row.kept = False
    row.expires_at = created + EXPIRY[scope.kind]
    row.package_dir = package_dir
    session.flush()
    return row

"""Daily cleanup of expired public visitor pipelines (#1096).

A visitor pipeline (``pipelines.visitor_session`` set) expires 7 days after
creation for an ``anon`` visitor and 30 days for a logged-in ``user`` one,
unless kept. Once a day the engine deletes every pipeline with
``expires_at < now AND NOT kept``: its versions, runs (with their node logs,
output chunks and state snapshots), batch runs, LangGraph checkpoints and
the generator package dir on disk. A pipeline without a visitor session is
never touched, and a package dir outside the generator out dir is refused.

The engine logs ONE line per sweep::

    generated_cleanup deleted=<n> pipelines, <m> runs, <k> package dirs
"""

from __future__ import annotations

import logging
import shutil
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from dap_engine.domain.run_state_machine import TERMINAL_STATUSES
from dap_engine.persistence.pipeline_models import PipelineORM, PipelineVersionORM
from dap_engine.persistence.run_models import (
    BatchRunORM,
    NodeExecutionLogORM,
    NodeOutputChunkORM,
    RunORM,
    StateSnapshotORM,
)

logger = logging.getLogger("dap.engine.generated_cleanup")

_CHUNK = 500


@dataclass
class CleanupResult:
    pipelines: int = 0
    runs: int = 0
    package_dirs: int = 0
    run_ids: list[str] = field(default_factory=list)
    refused_dirs: list[str] = field(default_factory=list)

    def log_line(self) -> str:
        return (
            f"generated_cleanup deleted={self.pipelines} pipelines, "
            f"{self.runs} runs, {self.package_dirs} package dirs"
        )


def _chunks[T](items: Sequence[T]) -> Iterator[Sequence[T]]:
    for i in range(0, len(items), _CHUNK):
        yield items[i : i + _CHUNK]


def is_inside(path: Path, root: Path) -> bool:
    """True when ``path`` resolves strictly below ``root`` (never ``root`` itself)."""
    try:
        resolved = path.expanduser().resolve()
        base = root.expanduser().resolve()
    except (OSError, RuntimeError):
        return False
    return resolved != base and resolved.is_relative_to(base)


def delete_expired_pipelines(
    session: Session, *, now: datetime | None = None
) -> tuple[CleanupResult, list[str]]:
    """Delete expired, un-kept visitor pipelines and everything under them.

    Returns the counts plus the package dirs the deleted rows pointed at; the
    caller removes those from disk after the transaction commits. A pipeline
    with a run still in flight is left for the next sweep.
    """
    now = now or datetime.now(UTC)
    result = CleanupResult()
    expired = session.execute(
        select(PipelineORM.id, PipelineORM.package_dir).where(
            PipelineORM.visitor_session.is_not(None),
            PipelineORM.expires_at.is_not(None),
            PipelineORM.expires_at < now,
            PipelineORM.kept.is_(False),
        )
    ).all()
    if not expired:
        return result, []

    candidate_ids = [row.id for row in expired]
    busy: set[str] = set()
    for chunk in _chunks(candidate_ids):
        busy.update(
            session.scalars(
                select(RunORM.pipeline_id).where(
                    RunORM.pipeline_id.in_(chunk),
                    RunORM.final_status.notin_(TERMINAL_STATUSES),
                )
            )
        )
    pipeline_ids = [pid for pid in candidate_ids if pid not in busy]
    package_dirs = [row.package_dir for row in expired if row.id not in busy and row.package_dir]

    run_ids: list[str] = []
    for chunk in _chunks(pipeline_ids):
        run_ids.extend(session.scalars(select(RunORM.id).where(RunORM.pipeline_id.in_(chunk))))
    for chunk in _chunks(run_ids):
        session.execute(delete(NodeOutputChunkORM).where(NodeOutputChunkORM.run_id.in_(chunk)))
        session.execute(delete(NodeExecutionLogORM).where(NodeExecutionLogORM.run_id.in_(chunk)))
        session.execute(delete(StateSnapshotORM).where(StateSnapshotORM.run_id.in_(chunk)))
        session.execute(delete(RunORM).where(RunORM.id.in_(chunk)))
    for chunk in _chunks(pipeline_ids):
        session.execute(delete(BatchRunORM).where(BatchRunORM.pipeline_id.in_(chunk)))
        session.execute(delete(PipelineVersionORM).where(PipelineVersionORM.pipeline_id.in_(chunk)))
        session.execute(delete(PipelineORM).where(PipelineORM.id.in_(chunk)))

    result.pipelines = len(pipeline_ids)
    result.runs = len(run_ids)
    result.run_ids = run_ids
    return result, package_dirs


def remove_package_dirs(
    package_dirs: Iterable[str], out_dir: Path | None, result: CleanupResult
) -> None:
    """Remove each package dir that is inside ``out_dir``; refuse (and log) the rest."""
    for raw in package_dirs:
        path = Path(raw)
        if out_dir is None or not is_inside(path, out_dir):
            result.refused_dirs.append(raw)
            logger.warning(
                "generated_cleanup refused package dir outside the generator out dir: %s", raw
            )
            continue
        resolved = path.expanduser().resolve()
        if not resolved.exists():
            continue
        try:
            if resolved.is_dir() and not resolved.is_symlink():
                shutil.rmtree(resolved)
            else:
                resolved.unlink()
        except OSError:
            logger.exception("generated_cleanup could not remove %s", resolved)
            continue
        result.package_dirs += 1


def run_generated_cleanup(
    session_factory: sessionmaker[Session],
    *,
    out_dir: Path | None,
    now: datetime | None = None,
) -> CleanupResult:
    """One sweep: delete the rows (one transaction), then the package dirs; log the count."""
    with session_factory() as session:
        result, package_dirs = delete_expired_pipelines(session, now=now)
        session.commit()
    remove_package_dirs(package_dirs, out_dir, result)
    logger.info(result.log_line())
    return result


async def delete_run_checkpoints(checkpointer: Any, run_ids: Iterable[str]) -> int:
    """Drop the LangGraph checkpoints of deleted runs (thread_id == run_id). Best-effort."""
    deleted = 0
    if checkpointer is None or not hasattr(checkpointer, "adelete_thread"):
        return deleted
    for run_id in run_ids:
        try:
            await checkpointer.adelete_thread(run_id)
        except Exception:
            logger.exception("generated_cleanup could not delete checkpoints of run %s", run_id)
            continue
        deleted += 1
    return deleted

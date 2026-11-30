"""Visitor scope + expiry of public generated pipelines (#1096).

Adds ``users.public_service`` and, on ``pipelines``, ``visitor_session``,
``visitor_kind``, ``expires_at``, ``kept`` and ``package_dir`` plus two
indexes. Additive + idempotent: fresh DBs get the columns from
``Base.metadata.create_all`` before this revision runs, so each step checks
first and the revision is a stamp there.

Revision ID: 0010_visitor_scope_expiry
Revises: 0009_interaction_log
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0010_visitor_scope_expiry"
down_revision: str | None = "0009_interaction_log"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

_PIPELINE_COLUMNS: tuple[tuple[str, sa.types.TypeEngine[Any], dict[str, Any]], ...] = (
    ("visitor_session", sa.String(255), {}),
    ("visitor_kind", sa.String(16), {}),
    ("expires_at", sa.DateTime(timezone=True), {}),
    ("kept", sa.Boolean(), {"nullable": False, "server_default": sa.false()}),
    ("package_dir", sa.Text(), {}),
)
_INDEXES = (
    ("ix_pipelines_visitor_session", "visitor_session"),
    ("ix_pipelines_expires_at", "expires_at"),
)


def _columns(table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}


def _indexes(table: str) -> set[str]:
    return {str(i["name"]) for i in sa.inspect(op.get_bind()).get_indexes(table) if i.get("name")}


def upgrade() -> None:
    if "public_service" not in _columns("users"):
        op.add_column(
            "users",
            sa.Column("public_service", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    existing = _columns("pipelines")
    for name, type_, kwargs in _PIPELINE_COLUMNS:
        if name not in existing:
            nullable = bool(kwargs.get("nullable", True))
            server_default = kwargs.get("server_default")
            op.add_column(
                "pipelines",
                sa.Column(name, type_, nullable=nullable, server_default=server_default),
            )
    indexes = _indexes("pipelines")
    for index_name, column in _INDEXES:
        if index_name not in indexes:
            op.create_index(index_name, "pipelines", [column])


def downgrade() -> None:
    indexes = _indexes("pipelines")
    for index_name, _column in _INDEXES:
        if index_name in indexes:
            op.drop_index(index_name, table_name="pipelines")
    existing = _columns("pipelines")
    with op.batch_alter_table("pipelines") as batch:
        for name, _type, _kwargs in reversed(_PIPELINE_COLUMNS):
            if name in existing:
                batch.drop_column(name)
    if "public_service" in _columns("users"):
        with op.batch_alter_table("users") as batch:
            batch.drop_column("public_service")

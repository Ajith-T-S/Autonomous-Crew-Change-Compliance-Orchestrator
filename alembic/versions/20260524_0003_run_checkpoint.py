"""add checkpoint columns to runs for crash recovery

Closes the design.md sec 8.2 / 9.4 crash-recovery gate: killing the
worker mid-run does not lose progress; the orchestrator resumes from
the persisted messages list on next FastAPI startup.

The five new columns:
    messages_checkpoint       -- JSONB serialised conversation
    step_checkpoint           -- the step number that produced the checkpoint
    in_tokens_checkpoint      -- cumulative input tokens at checkpoint
    out_tokens_checkpoint     -- cumulative output tokens at checkpoint
    resumed_count             -- how many times this run has been resumed
                                 (incremented on each resume, useful in audit)
    resumed_at                -- timestamp of the last resume

We use JSONB (not JSON) so the checkpoint column is queryable / indexable
later if we ever need to find runs by content (e.g. "find runs where
the orchestrator picked candidate M002").

Revision ID: 20260524_0003
Revises: 20260523_0002
Create Date: 2026-05-24
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "20260524_0003"
down_revision: Union[str, None] = "20260523_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "runs",
        sa.Column("messages_checkpoint", postgresql.JSONB(), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("step_checkpoint", sa.Integer(), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("in_tokens_checkpoint", sa.Integer(), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column("out_tokens_checkpoint", sa.Integer(), nullable=True),
    )
    op.add_column(
        "runs",
        sa.Column(
            "resumed_count",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
    )
    op.add_column(
        "runs",
        sa.Column("resumed_at", sa.DateTime(timezone=True), nullable=True),
    )
    # Partial index to make resume_orphan_runs() cheap: only runs
    # actually eligible for resume are indexed.
    op.create_index(
        "ix_runs_resumable",
        "runs",
        ["created_at"],
        postgresql_where=sa.text(
            "status = 'running' AND messages_checkpoint IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index("ix_runs_resumable", table_name="runs")
    for col in ("resumed_at", "resumed_count", "out_tokens_checkpoint",
                "in_tokens_checkpoint", "step_checkpoint",
                "messages_checkpoint"):
        op.drop_column("runs", col)

"""add attributes JSON column to flights

Adds a nullable JSON column to the flights table so per-flight metadata
(carrier-specific fields, demo cancellation triggers, etc.) can live
with the row without proliferating columns. Matches the attributes
pattern already used on mariners, certificates, and port_rules.

Revision ID: 20260523_0002
Revises: 20260523_0001
Create Date: 2026-05-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "20260523_0002"
down_revision: Union[str, None] = "20260523_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("flights", sa.Column("attributes", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("flights", "attributes")

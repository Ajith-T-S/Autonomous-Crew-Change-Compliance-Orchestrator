"""initial schema -- pgvector extension + empty CCO tables

Creates the eleven tables called out in docs/design.md sections 8 and 9.1
plus the pgvector extension. Schemas are intentionally minimal at this
scaffolding stage -- primary keys, idempotency keys, and the timestamps
the orchestrator/audit-log code will rely on. Columns will be widened
in follow-up migrations as the agents and tool servers land.

Revision ID: 20260523_0001
Revises:
Create Date: 2026-05-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

# revision identifiers, used by Alembic.
revision: str = "20260523_0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ---- extensions ----
    op.execute("CREATE EXTENSION IF NOT EXISTS vector;")

    # ---- run lifecycle ----
    op.create_table(
        "runs",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("session_id", sa.String(length=128), nullable=True),
        sa.Column("trigger_type", sa.String(length=32), nullable=False),
        sa.Column("trigger_payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="created"),
        sa.Column("plan", sa.JSON(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(10, 4), nullable=True),
        sa.Column("wall_clock_sec", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_runs_status", "runs", ["status"])
    op.create_index("ix_runs_created_at", "runs", ["created_at"])

    op.create_table(
        "approvals",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), sa.ForeignKey("runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="pending"),
        sa.Column("decision", sa.String(length=32), nullable=True),
        sa.Column("decided_by", sa.String(length=128), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_approvals_run_id", "approvals", ["run_id"])
    op.create_index("ix_approvals_status", "approvals", ["status"])

    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("run_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("step_id", sa.String(length=64), nullable=True),
        sa.Column("actor", sa.String(length=64), nullable=False),  # 'orchestrator' | subagent name | 'reviewer'
        sa.Column("event", sa.String(length=64), nullable=False),  # 'tool_call' | 'plan_drafted' | ...
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("idempotency_key", name="uq_audit_log_idempotency_key"),
    )

    # ---- semantic memory ----
    op.create_table(
        "documents",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("source", sa.String(length=64), nullable=False),  # 'port_playbook' | 'charterer_brief' | 'incident'
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("metadata", sa.JSON(), nullable=True),
        sa.Column("embedding", Vector(1536), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_documents_source", "documents", ["source"])

    # ---- seeded reference data (mock-tool backing tables) ----
    op.create_table(
        "mariners",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("rank", sa.String(length=64), nullable=False),
        sa.Column("nationality", sa.String(length=64), nullable=False),
        sa.Column("dp_class", sa.String(length=16), nullable=True),
        sa.Column("available_from", sa.Date(), nullable=True),
        sa.Column("last_assignment_at", sa.Date(), nullable=True),
        sa.Column("home_airport", sa.String(length=8), nullable=True),
        sa.Column("attributes", sa.JSON(), nullable=True),
    )
    op.create_index("ix_mariners_rank", "mariners", ["rank"])
    op.create_index("ix_mariners_nationality", "mariners", ["nationality"])

    op.create_table(
        "certificates",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("mariner_id", sa.String(length=32), sa.ForeignKey("mariners.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),  # 'stcw' | 'medical' | 'vaccination' | ...
        sa.Column("status", sa.String(length=32), nullable=False),  # 'valid' | 'expired' | 'pending'
        sa.Column("valid_from", sa.Date(), nullable=True),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("attributes", sa.JSON(), nullable=True),
    )
    op.create_index("ix_certificates_mariner_id", "certificates", ["mariner_id"])
    op.create_index("ix_certificates_kind", "certificates", ["kind"])

    op.create_table(
        "visa_rules",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("nationality", sa.String(length=64), nullable=False),
        sa.Column("destination_country", sa.String(length=64), nullable=False),
        sa.Column("requirement", sa.String(length=64), nullable=False),  # 'visa_free' | 'transit_visa' | 'visa_required'
        sa.Column("lead_time_days", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
    )
    op.create_index("ix_visa_rules_lookup", "visa_rules", ["nationality", "destination_country"])

    op.create_table(
        "flights",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("origin", sa.String(length=8), nullable=False),
        sa.Column("dest", sa.String(length=8), nullable=False),
        sa.Column("depart_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("arrive_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("carrier", sa.String(length=32), nullable=False),
        sa.Column("price_usd", sa.Numeric(10, 2), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="scheduled"),
    )
    op.create_index("ix_flights_route", "flights", ["origin", "dest", "depart_at"])

    op.create_table(
        "port_rules",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("port_code", sa.String(length=8), nullable=False),  # e.g. 'SGSIN', 'NLRTM'
        sa.Column("rule_kind", sa.String(length=64), nullable=False),  # 'embark_doc' | 'restriction' | ...
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("attributes", sa.JSON(), nullable=True),
    )
    op.create_index("ix_port_rules_port_code", "port_rules", ["port_code"])

    # ---- notification + SLA bookkeeping ----
    op.create_table(
        "messages",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("audience", sa.String(length=64), nullable=False),  # 'master' | 'ops' | 'agent' | 'reviewer'
        sa.Column("template_id", sa.String(length=64), nullable=True),
        sa.Column("to_address", sa.String(length=256), nullable=False),
        sa.Column("subject", sa.String(length=256), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="queued"),  # 'queued' | 'sent' | 'failed'
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("idempotency_key", name="uq_messages_idempotency_key"),
    )

    op.create_table(
        "sla_timers",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("run_id", sa.String(length=64), nullable=False, index=True),
        sa.Column("message_id", sa.String(length=64), sa.ForeignKey("messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.String(length=64), nullable=False),  # 'ack' | 'escalation' | ...
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="armed"),  # 'armed' | 'fired' | 'cancelled'
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sla_timers_due_at", "sla_timers", ["due_at"])


def downgrade() -> None:
    op.drop_index("ix_sla_timers_due_at", table_name="sla_timers")
    op.drop_table("sla_timers")

    op.drop_table("messages")

    op.drop_index("ix_port_rules_port_code", table_name="port_rules")
    op.drop_table("port_rules")

    op.drop_index("ix_flights_route", table_name="flights")
    op.drop_table("flights")

    op.drop_index("ix_visa_rules_lookup", table_name="visa_rules")
    op.drop_table("visa_rules")

    op.drop_index("ix_certificates_kind", table_name="certificates")
    op.drop_index("ix_certificates_mariner_id", table_name="certificates")
    op.drop_table("certificates")

    op.drop_index("ix_mariners_nationality", table_name="mariners")
    op.drop_index("ix_mariners_rank", table_name="mariners")
    op.drop_table("mariners")

    op.drop_index("ix_documents_source", table_name="documents")
    op.drop_table("documents")

    op.drop_table("audit_log")

    op.drop_index("ix_approvals_status", table_name="approvals")
    op.drop_index("ix_approvals_run_id", table_name="approvals")
    op.drop_table("approvals")

    op.drop_index("ix_runs_created_at", table_name="runs")
    op.drop_index("ix_runs_status", table_name="runs")
    op.drop_table("runs")

    op.execute("DROP EXTENSION IF EXISTS vector;")

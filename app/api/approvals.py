"""HTTP routes for the HITL approval inbox.

GET  /api/approvals/{id}        -> approval row + the plan artifact
POST /api/approvals/{id}/decide -> reviewer's decision; idempotent via
                                    UPDATE ... WHERE status='pending'.

The approval page (frontend/approve.html) reads the first and POSTs the
second. The orchestrator's publish_plan_handler polls the row in the
background and unblocks when status transitions away from 'pending'.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, status as http_status
from pydantic import BaseModel, Field
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger

router = APIRouter(prefix="/api/approvals", tags=["approvals"])
log = get_logger("api.approvals")


# Decision verbs map to terminal `approvals.status` values:
#   'approve'  -> 'approved'
#   'reject'   -> 'rejected'
#   'changes'  -> 'changes_requested'
_DECISION_TO_STATUS: dict[str, str] = {
    "approve": "approved",
    "reject":  "rejected",
    "changes": "changes_requested",
}


class DecisionRequest(BaseModel):
    decision: Literal["approve", "reject", "changes"]
    decided_by: str | None = Field(
        default=None,
        description="Email or name of the reviewer. Optional but recommended.",
    )
    note: str | None = Field(
        default=None,
        description="Free-text reason. Required for 'reject' or 'changes'?  "
                    "Not enforced -- the prompt nudges, the UI nags, but the "
                    "API accepts a null note.",
    )


def _row_to_dict(row: Any) -> dict[str, Any]:
    m = dict(row._mapping)  # noqa: SLF001
    for k in ("created_at", "decided_at"):
        v = m.get(k)
        if isinstance(v, datetime):
            m[k] = v.isoformat()
    return m


@router.get("/{approval_id}")
async def get_approval(approval_id: str) -> dict[str, Any]:
    """Return the approval row including the plan artifact."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                SELECT id, run_id, artifact, status, decision,
                       decided_by, note, created_at, decided_at
                FROM approvals WHERE id = :id
                """
            ),
            {"id": approval_id},
        )
        row = result.first()
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=f"approval {approval_id!r} not found",
        )
    return _row_to_dict(row)


@router.post("/{approval_id}/decide")
async def post_decision(
    approval_id: str,
    body: DecisionRequest,
) -> dict[str, Any]:
    """Record the reviewer's decision.

    Uses UPDATE ... WHERE status='pending' so a second click is rejected
    with 409. The orchestrator's poll loop picks up the new status within
    one polling interval (default 2s).
    """
    new_status = _DECISION_TO_STATUS[body.decision]

    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                UPDATE approvals
                SET status     = :new_status,
                    decision   = :decision,
                    decided_by = :decided_by,
                    note       = :note,
                    decided_at = now()
                WHERE id = :id AND status = 'pending'
                RETURNING id, run_id, status, decision,
                          decided_by, note, decided_at, created_at
                """
            ),
            {
                "id":         approval_id,
                "new_status": new_status,
                "decision":   body.decision,
                "decided_by": body.decided_by,
                "note":       body.note,
            },
        )
        row = result.first()
        await session.commit()

    if row is None:
        # Either the id is unknown OR it's already decided.
        # Distinguish for a better error.
        async with session_scope() as session:
            chk = await session.execute(
                text("SELECT status FROM approvals WHERE id = :id"),
                {"id": approval_id},
            )
            existing = chk.first()
        if existing is None:
            raise HTTPException(
                status_code=http_status.HTTP_404_NOT_FOUND,
                detail=f"approval {approval_id!r} not found",
            )
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=f"approval {approval_id!r} already decided "
                   f"(status={existing.status!r})",
        )

    log.info(
        "approval_decided",
        approval_id=approval_id,
        run_id=row.run_id,
        decision=row.decision,
        status=row.status,
        decided_by=row.decided_by,
    )

    # Also write a milestone to audit_log (idempotent via uniqueness on
    # idempotency_key = run_id:audit:approval_decision).
    audit_key = f"{row.run_id}:audit:approval_decided"
    async with session_scope() as session:
        existing = await session.execute(
            text("SELECT id FROM audit_log WHERE idempotency_key = :k"),
            {"k": audit_key},
        )
        if existing.first() is None:
            await session.execute(
                text(
                    """
                    INSERT INTO audit_log (
                        run_id, step_id, actor, event,
                        payload, idempotency_key
                    ) VALUES (
                        :run_id, 'approval', 'reviewer',
                        'approval_decided', CAST(:payload AS json), :k
                    )
                    """
                ),
                {
                    "run_id":  row.run_id,
                    "payload": json.dumps({
                        "approval_id": approval_id,
                        "decision":    body.decision,
                        "status":      new_status,
                        "decided_by":  body.decided_by,
                    }),
                    "k": audit_key,
                },
            )
            await session.commit()

    return _row_to_dict(row)

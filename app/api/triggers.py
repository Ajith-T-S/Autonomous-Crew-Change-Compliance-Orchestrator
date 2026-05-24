"""HTTP routes for trigger + run lifecycle.

POST /trigger  -> create a run, kick orchestrator as background task,
                  return 202 with run_id.
GET  /runs/{id} -> inspect run state + plan (when available).

The orchestrator runs in-process via FastAPI's BackgroundTasks. That's
fine for a demo on one VM; production would put it on a separate worker.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger
from app.orchestrator.definition import build_spec as build_orchestrator
from app.orchestrator.runner import run_orchestrator, OrchestratorError
from app.orchestrator.schemas import OrchestratorBrief, TriggerRequest
from app.specialists.runner import BudgetExceededError, ResultSchemaError

router = APIRouter(tags=["triggers"])
log = get_logger("api.triggers")


def _new_run_id() -> str:
    return f"run_{uuid.uuid4().hex[:12]}"


async def _orchestrator_background(run_id: str, trigger: TriggerRequest) -> None:
    """Background task: run the orchestrator and update the runs row.

    Exceptions are caught and logged here -- BackgroundTasks doesn't
    propagate them anywhere useful, so the run row is our trail.
    """
    log.info("orchestrator_background_start", run_id=run_id)
    spec = build_orchestrator()
    brief = OrchestratorBrief(run_id=run_id, trigger=trigger)
    try:
        result, stats = await run_orchestrator(spec, brief)
    except BudgetExceededError as exc:
        await _mark_failed(run_id, f"budget_exceeded: {exc}")
        return
    except ResultSchemaError as exc:
        await _mark_failed(run_id, f"result_schema_error: {exc}")
        return
    except OrchestratorError as exc:
        await _mark_failed(run_id, f"orchestrator_error: {exc}")
        return
    except Exception as exc:  # noqa: BLE001
        log.error("orchestrator_background_crash",
                  run_id=run_id, error=str(exc))
        await _mark_failed(run_id, f"unexpected_error: {exc}")
        return

    log.info(
        "orchestrator_background_done",
        run_id=run_id,
        status=result.status,
        steps=stats.steps,
        spend_usd=stats.spend_usd,
    )
    # publish_plan already updated runs.plan + status=pending_approval.
    # We just stamp cost + wall-clock here.
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    UPDATE runs
                    SET cost_usd = :cost,
                        updated_at = now()
                    WHERE id = :rid
                    """
                ),
                {"cost": float(stats.spend_usd), "rid": run_id},
            )


async def _mark_failed(run_id: str, reason: str) -> None:
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    UPDATE runs
                    SET status = 'failed',
                        plan = CAST(:plan AS json),
                        updated_at = now()
                    WHERE id = :rid
                    """
                ),
                {
                    "plan": json.dumps({"error": reason}),
                    "rid": run_id,
                },
            )
    log.error("run_marked_failed", run_id=run_id, reason=reason)


@router.post(
    "/trigger",
    status_code=status.HTTP_202_ACCEPTED,
)
async def post_trigger(
    body: TriggerRequest,
    background_tasks: BackgroundTasks,
) -> JSONResponse:
    """Create a run and kick the orchestrator as a background task.

    Returns 202 with the run_id; the caller polls GET /runs/{id} (or
    watches MailHog for the approval-request email when HITL lands).
    """
    run_id = _new_run_id()
    log.info(
        "trigger_received",
        run_id=run_id,
        type=body.type,
        vessel_id=body.vessel.id,
        rank=body.rank,
    )

    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO runs (id, trigger_type, trigger_payload, status)
                    VALUES (:id, :ttype, CAST(:payload AS json), 'running')
                    """
                ),
                {
                    "id": run_id,
                    "ttype": body.type,
                    "payload": json.dumps(body.model_dump(mode="json")),
                },
            )

    background_tasks.add_task(_orchestrator_background, run_id, body)

    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={
            "run_id": run_id,
            "status": "running",
            "message": "orchestrator launched as background task; "
                       "poll GET /runs/{run_id} for progress",
        },
    )


@router.get("/runs/{run_id}")
async def get_run(run_id: str) -> dict[str, Any]:
    """Inspect a run's current state and (when assembled) its plan."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                SELECT id, session_id, trigger_type, trigger_payload,
                       status, plan, cost_usd, wall_clock_sec,
                       created_at, updated_at
                FROM runs WHERE id = :id
                """
            ),
            {"id": run_id},
        )
        row = result.first()
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=f"run {run_id!r} not found",
        )
    m = dict(row._mapping)  # noqa: SLF001
    # asyncpg returns numeric as Decimal; convert for JSON.
    if m.get("cost_usd") is not None:
        m["cost_usd"] = float(m["cost_usd"])
    # datetimes -> isoformat
    for k in ("created_at", "updated_at"):
        if m.get(k) is not None:
            m[k] = m[k].isoformat()
    return m

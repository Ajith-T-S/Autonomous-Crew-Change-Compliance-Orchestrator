"""Resume orphan orchestrator runs on FastAPI startup.

When the FastAPI worker is killed mid-run (an exception, a SIGKILL,
or a Docker restart), any in-flight orchestrator background task dies
with it. The runs table is the only thing that survives.

On the NEXT startup we scan for runs that:
    - status = 'running'
    - have a non-null messages_checkpoint
    - were created in the last RESUME_WINDOW_HOURS (default 24h)

and re-launch them. The orchestrator's run_orchestrator() detects the
checkpoint, loads it, and continues from step N+1. Idempotency keys on
side-effecting tools keep the replay safe.

Closes design.md sec 9.4: "Killing the FastAPI worker mid-run does not
lose progress; restarting the worker resumes the session."
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger
from app.orchestrator.schemas import TriggerRequest

log = get_logger("orchestrator.resume")

RESUME_WINDOW_HOURS = int(os.environ.get("CCO_RESUME_WINDOW_HOURS", "24"))


# Type alias for a launcher: takes (run_id, trigger), returns a coroutine.
Launcher = Callable[[str, TriggerRequest], Awaitable[None]]


async def find_orphan_runs() -> list[dict[str, Any]]:
    """Return rows for runs eligible to be resumed.

    Pure read; does not modify any state. The caller decides whether
    and how to re-launch each one.
    """
    # Compute the cutoff in Python and bind as a real datetime --
    # asyncpg rejects strings for interval casts client-side.
    cutoff = datetime.now(timezone.utc) - timedelta(hours=RESUME_WINDOW_HOURS)
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                SELECT id, trigger_payload, step_checkpoint, resumed_count
                FROM runs
                WHERE status = 'running'
                  AND messages_checkpoint IS NOT NULL
                  AND created_at > :cutoff
                ORDER BY created_at
                """
            ),
            {"cutoff": cutoff},
        )
        rows = result.all()
    out = []
    for r in rows:
        m = dict(r._mapping)  # noqa: SLF001
        out.append({
            "run_id": m["id"],
            "trigger_payload": m["trigger_payload"],
            "step_checkpoint": m["step_checkpoint"],
            "resumed_count": m["resumed_count"],
        })
    return out


async def resume_orphan_runs(launcher: Launcher | None = None) -> list[str]:
    """Find orphan runs and dispatch each one to `launcher`.

    Returns the list of run_ids that were re-launched.

    The launcher is injected so tests can pass a recording stub. In
    production, the FastAPI lifespan hook passes a function that schedules
    the orchestrator on the running event loop via asyncio.create_task().
    """
    if launcher is None:
        from app.api.triggers import (  # local import: avoids circular
            _orchestrator_background,
        )
        launcher = _orchestrator_background

    rows = await find_orphan_runs()
    if not rows:
        log.info("resume_scan_clean", checked=0, resumed=0)
        return []

    resumed: list[str] = []
    for row in rows:
        run_id = row["run_id"]
        trigger_payload = row["trigger_payload"]
        try:
            trigger = TriggerRequest.model_validate(trigger_payload)
        except Exception as exc:  # noqa: BLE001
            log.error(
                "resume_trigger_invalid",
                run_id=run_id,
                error=str(exc),
            )
            continue
        log.info(
            "resume_dispatch",
            run_id=run_id,
            from_step=row["step_checkpoint"],
            prior_resumed_count=row["resumed_count"],
        )
        # Fire and forget: the launcher schedules background work and
        # returns immediately. The orchestrator inside picks up the
        # checkpoint and continues.
        asyncio.create_task(launcher(run_id, trigger))
        resumed.append(run_id)

    log.info("resume_scan_done", checked=len(rows), resumed=len(resumed))
    return resumed

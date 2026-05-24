"""Watch a live orchestrator run; report milestones as they happen.

Usage:
    uv run python -m scripts.watch_smoketest <run_id>

Polls every 8s. Prints lines like:
    [HH:MM:SS] status=running  audit_rows=2  messages=1  approval=none
    [HH:MM:SS] >>> APPROVAL_READY  approval_id=approval_xxx_yyy
    [HH:MM:SS] status=plan_published  audit_rows=5  messages=4  approval=approved
"""

from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime

from sqlalchemy import text

from app.db import dispose_engine, session_scope


async def poll_once(run_id: str) -> dict[str, object]:
    async with session_scope() as session:
        row = (await session.execute(
            text("SELECT status, cost_usd FROM runs WHERE id = :rid"),
            {"rid": run_id},
        )).first()
        run_status = row.status if row else "(unknown)"
        cost = float(row.cost_usd) if row and row.cost_usd is not None else None

        audit_n = (await session.execute(
            text("SELECT COUNT(*) FROM audit_log WHERE run_id = :rid"),
            {"rid": run_id},
        )).scalar_one()

        msg_n = (await session.execute(
            text("SELECT COUNT(*) FROM messages WHERE run_id = :rid"),
            {"rid": run_id},
        )).scalar_one()

        appr = (await session.execute(
            text(
                "SELECT id, status, decision FROM approvals "
                "WHERE run_id = :rid ORDER BY created_at DESC LIMIT 1"
            ),
            {"rid": run_id},
        )).first()
        if appr is None:
            approval_state = "none"
            approval_id = None
        else:
            approval_state = f"{appr.status}" + (
                f"/{appr.decision}" if appr.decision else ""
            )
            approval_id = appr.id

    return {
        "run_status": run_status,
        "cost": cost,
        "audit_n": audit_n,
        "msg_n": msg_n,
        "approval_state": approval_state,
        "approval_id": approval_id,
    }


def fmt_state(s: dict[str, object]) -> str:
    cost = f"${s['cost']:.4f}" if s["cost"] is not None else "-"
    return (
        f"status={s['run_status']!s:18s}  "
        f"audit={s['audit_n']:>2}  msgs={s['msg_n']:>2}  "
        f"approval={s['approval_state']!s:24s}  cost={cost}"
    )


async def watch(run_id: str, interval: float = 8.0, max_minutes: float = 20.0) -> None:
    deadline = time.monotonic() + max_minutes * 60
    last_state: dict[str, object] | None = None
    approval_announced = False
    print(f"[{datetime.now().strftime('%H:%M:%S')}] watching {run_id} "
          f"(poll {interval}s, max {max_minutes}m)")
    while time.monotonic() < deadline:
        s = await poll_once(run_id)
        # Only print when something interesting changed (cuts noise).
        if last_state is None or s != last_state:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] {fmt_state(s)}",
                  flush=True)
            last_state = s
        # Big-deal milestones get a banner line.
        if (s["approval_id"] and s["approval_state"].startswith("pending")
                and not approval_announced):
            print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> APPROVAL_READY  "
                  f"approval_id={s['approval_id']}", flush=True)
            print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> "
                  f"OPEN http://127.0.0.1:8000/approve.html?id={s['approval_id']}",
                  flush=True)
            approval_announced = True
        if s["run_status"] in ("plan_published", "completed", "failed"):
            print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> "
                  f"RUN_COMPLETE  final_status={s['run_status']!r}",
                  flush=True)
            return
        if s["approval_state"].startswith(("rejected", "changes_requested",
                                           "timed_out")):
            print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> "
                  f"APPROVAL_TERMINAL  state={s['approval_state']!r}",
                  flush=True)
        await asyncio.sleep(interval)
    print(f"[{datetime.now().strftime('%H:%M:%S')}] >>> "
          f"TIMEOUT after {max_minutes}m", flush=True)


async def main() -> int:
    if len(sys.argv) < 2:
        print("usage: python -m scripts.watch_smoketest <run_id>",
              file=sys.stderr)
        return 2
    run_id = sys.argv[1]
    try:
        await watch(run_id)
    finally:
        await dispose_engine()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""HITL approval gate verification -- end-to-end round-trip, no LLM.

Exercises:
    1. publish_plan_handler creates an approvals row + sends MailHog email.
    2. publish_plan_handler BLOCKS on the row.
    3. POST /api/approvals/{id}/decide updates the row.
    4. publish_plan_handler unblocks, returns the decision.
    5. A second decide POST returns 409 (idempotency).
    6. audit_log row is written when a decision is recorded.
    7. /approve.html is served and references /api/approvals/{id}.
    8. Bonus: timeout path works (set timeout=2s, never decide, see timed_out).

Uses FastAPI's in-process ASGI transport via httpx.AsyncClient so we
don't have to spin up a real server. The orchestrator's publish_plan
handler and the approvals API run in the same event loop, sharing the
DB pool.

Run:
    uv run python -m scripts.verify_hitl
"""

from __future__ import annotations

import asyncio
import json
import os
import uuid

# Override HITL settings BEFORE importing app modules so the cached
# Settings singleton picks them up. We want fast verifier runs.
os.environ["HITL_APPROVAL_POLL_INTERVAL_SECONDS"] = "0.2"
# Per-test overrides for timeout happen inside the tests.

import httpx
from httpx import ASGITransport
from sqlalchemy import text

from app.api.main import app as fastapi_app
from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.orchestrator.host_tools import HostContext, publish_plan_handler
from app.orchestrator.schemas import (
    CandidatePick,
    EmbarkInfo,
    PlanArtifact,
    TriggerRequest,
    VesselInfo,
)
from app.settings import get_settings

configure_logging()


MAILHOG_API = "http://localhost:8025/api/v1/messages"


def _make_plan(run_id: str) -> PlanArtifact:
    trigger = TriggerRequest(
        type="emergency",
        vessel=VesselInfo(id="V001", name="MV Nordic Aurora",
                          type="Chemical Tanker", flag="BS"),
        rank="Chief Engineer",
        embark=EmbarkInfo(port="Singapore", port_code="SGSIN",
                          country="Singapore", date="2026-06-02"),
    )
    return PlanArtifact(
        run_id=run_id,
        trigger=trigger,
        candidate=CandidatePick(
            mariner_id="M001",
            name="Juan Dela Cruz",
            nationality="Philippines",
            rank_score=0.88,
            rationale="Top of Crew Matching shortlist.",
        ),
        compliance={"run_id": run_id, "overall_status": "warnings_only",
                    "summary": "M001 medical expiring soon."},
        itinerary={"run_id": run_id, "final_status": "rebooked",
                   "rebooking_events": [{"cancelled_flight_id": "F001",
                                          "cancelled_at_watch_count": 2}],
                   "summary": "F001 cancelled; rebooked F002."},
        port_docs={"run_id": run_id, "port_exists": True,
                   "required_documents": [{"rule_id": "P001"}],
                   "summary": "SGSIN brief for PH."},
        notifications={"run_id": run_id,
                       "dispatched": [{"step_id": "master_briefing",
                                       "status": "sent"}],
                       "summary": "Master briefing sent."},
    )


async def _seed_run(run_id: str) -> None:
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO runs (id, trigger_type, trigger_payload, status)
                    VALUES (:id, 'emergency', CAST(:p AS json), 'running')
                    """
                ),
                {
                    "id": run_id,
                    "p": json.dumps({"verifier": "hitl"}),
                },
            )


async def _read_approval_id_for(run_id: str) -> str | None:
    """The approval_id is created inside publish_plan_handler; we have to
    discover it from the approvals table once the handler has inserted it."""
    async with session_scope() as session:
        result = await session.execute(
            text("SELECT id FROM approvals WHERE run_id = :rid "
                 "ORDER BY created_at DESC LIMIT 1"),
            {"rid": run_id},
        )
        row = result.first()
    return row.id if row else None


async def _wait_for_approval_row(run_id: str, timeout: float = 5.0) -> str:
    deadline = asyncio.get_event_loop().time() + timeout
    while asyncio.get_event_loop().time() < deadline:
        approval_id = await _read_approval_id_for(run_id)
        if approval_id is not None:
            return approval_id
        await asyncio.sleep(0.05)
    raise AssertionError(f"no approval row appeared for run {run_id} "
                         f"within {timeout}s")


async def _clear_mailhog() -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        await client.delete(MAILHOG_API)


async def _mailhog_subjects() -> list[str]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(MAILHOG_API)
        r.raise_for_status()
        return [m["Content"]["Headers"]["Subject"][0] for m in r.json()]


async def _mailhog_bodies() -> list[str]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(MAILHOG_API)
        r.raise_for_status()
        return [m["Content"]["Body"] for m in r.json()]


# ---------------------------------------------------------------------------
# Test 1: happy path -- handler blocks, reviewer approves, handler unblocks
# ---------------------------------------------------------------------------

async def test_approve_path() -> None:
    run_id = f"hitl_test_approve_{uuid.uuid4().hex[:6]}"
    print(f"\n--- Test 1: approve path ({run_id}) ---")

    await _seed_run(run_id)
    await _clear_mailhog()

    plan = _make_plan(run_id)
    ctx = HostContext(run_id=run_id)

    # Launch publish_plan_handler as a task; it will block on the poll loop.
    handler_task = asyncio.create_task(
        publish_plan_handler({"plan": plan.model_dump(mode="json")}, ctx)
    )

    # Wait for the approvals row to appear.
    approval_id = await _wait_for_approval_row(run_id)
    print(f"  approval row created:  {approval_id}")

    # MailHog should have the approval-request email.
    subjects = await _mailhog_subjects()
    expected_subject = f"[CCO {run_id}] Crew-change plan pending review"
    assert expected_subject in subjects, (
        f"expected {expected_subject!r} in MailHog, got {subjects}"
    )
    bodies = await _mailhog_bodies()
    assert any(approval_id in b for b in bodies), \
        "deep link with approval_id should appear in email body"
    print(f"  approval email landed: {expected_subject!r}")

    # POST decision via the ASGI app.
    transport = ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport,
                                  base_url="http://test") as client:
        res = await client.post(
            f"/api/approvals/{approval_id}/decide",
            json={"decision": "approve",
                  "decided_by": "verifier@cco.example",
                  "note": "Looks good."},
        )
    assert res.status_code == 200, f"decide POST: {res.status_code} {res.text}"
    print(f"  decision POST 200, body status={res.json()['status']!r}")

    # Handler should unblock within a poll interval or two.
    result_str = await asyncio.wait_for(handler_task, timeout=5.0)
    result = json.loads(result_str)
    print(f"  handler returned:      status={result['status']!r}, "
          f"decision={result['decision']!r}")
    assert result["status"] == "approved"
    assert result["decision"] == "approve"
    assert result["decided_by"] == "verifier@cco.example"
    assert result["note"] == "Looks good."

    # Second decision attempt should 409.
    async with httpx.AsyncClient(transport=transport,
                                  base_url="http://test") as client:
        res2 = await client.post(
            f"/api/approvals/{approval_id}/decide",
            json={"decision": "reject"},
        )
    assert res2.status_code == 409, (
        f"second decision should 409, got {res2.status_code}: {res2.text}"
    )
    print(f"  second decide -> 409 (already decided)")

    # audit_log row was written by the decide endpoint.
    async with session_scope() as session:
        r = await session.execute(
            text("SELECT event, idempotency_key FROM audit_log "
                 "WHERE run_id = :rid AND event = 'approval_decided'"),
            {"rid": run_id},
        )
        rows = r.all()
    assert len(rows) == 1, f"expected 1 audit row, got {len(rows)}"
    assert rows[0].idempotency_key == f"{run_id}:audit:approval_decided"
    print(f"  audit_log: 1 row, key={rows[0].idempotency_key!r}")


# ---------------------------------------------------------------------------
# Test 2: reject path
# ---------------------------------------------------------------------------

async def test_reject_path() -> None:
    run_id = f"hitl_test_reject_{uuid.uuid4().hex[:6]}"
    print(f"\n--- Test 2: reject path ({run_id}) ---")

    await _seed_run(run_id)

    plan = _make_plan(run_id)
    ctx = HostContext(run_id=run_id)
    handler_task = asyncio.create_task(
        publish_plan_handler({"plan": plan.model_dump(mode="json")}, ctx)
    )
    approval_id = await _wait_for_approval_row(run_id)

    transport = ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport,
                                  base_url="http://test") as client:
        res = await client.post(
            f"/api/approvals/{approval_id}/decide",
            json={"decision": "reject", "decided_by": "v@cco.example",
                  "note": "Compliance blockers unresolved."},
        )
    assert res.status_code == 200
    result = json.loads(await asyncio.wait_for(handler_task, timeout=5.0))
    print(f"  handler returned: status={result['status']!r}")
    assert result["status"] == "rejected"
    assert result["decision"] == "reject"


# ---------------------------------------------------------------------------
# Test 3: changes_requested path
# ---------------------------------------------------------------------------

async def test_changes_path() -> None:
    run_id = f"hitl_test_changes_{uuid.uuid4().hex[:6]}"
    print(f"\n--- Test 3: changes path ({run_id}) ---")

    await _seed_run(run_id)

    plan = _make_plan(run_id)
    ctx = HostContext(run_id=run_id)
    handler_task = asyncio.create_task(
        publish_plan_handler({"plan": plan.model_dump(mode="json")}, ctx)
    )
    approval_id = await _wait_for_approval_row(run_id)

    transport = ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport,
                                  base_url="http://test") as client:
        res = await client.post(
            f"/api/approvals/{approval_id}/decide",
            json={"decision": "changes",
                  "note": "Try the next-cheapest itinerary."},
        )
    assert res.status_code == 200
    result = json.loads(await asyncio.wait_for(handler_task, timeout=5.0))
    print(f"  handler returned: status={result['status']!r}")
    assert result["status"] == "changes_requested"


# ---------------------------------------------------------------------------
# Test 4: timeout path
# ---------------------------------------------------------------------------

async def test_timeout_path() -> None:
    run_id = f"hitl_test_timeout_{uuid.uuid4().hex[:6]}"
    print(f"\n--- Test 4: timeout path ({run_id}) ---")

    # Hot-patch the settings for THIS test only. We have to clear the
    # lru_cache so the new value is picked up.
    get_settings.cache_clear()
    os.environ["HITL_APPROVAL_TIMEOUT_SECONDS"] = "2"
    settings = get_settings()
    assert settings.hitl_approval_timeout_seconds == 2, (
        "env override didn't take effect"
    )

    try:
        await _seed_run(run_id)
        plan = _make_plan(run_id)
        ctx = HostContext(run_id=run_id)
        handler_task = asyncio.create_task(
            publish_plan_handler({"plan": plan.model_dump(mode="json")}, ctx)
        )
        # Don't decide. Wait for timeout + slack.
        result = json.loads(await asyncio.wait_for(handler_task, timeout=6.0))
        print(f"  handler returned: status={result['status']!r}")
        assert result["status"] == "timed_out"

        # Approval row should be marked timed_out so a late click sees the truth.
        async with session_scope() as session:
            r = await session.execute(
                text("SELECT status FROM approvals WHERE run_id = :rid"),
                {"rid": run_id},
            )
            row = r.first()
        assert row is not None
        assert row.status == "timed_out", (
            f"approval row should be timed_out, got {row.status!r}"
        )
        print(f"  approval row status: 'timed_out' (persisted)")
    finally:
        del os.environ["HITL_APPROVAL_TIMEOUT_SECONDS"]
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Test 5: /approve.html is served and looks right
# ---------------------------------------------------------------------------

async def test_approve_page_served() -> None:
    print(f"\n--- Test 5: /approve.html ---")
    transport = ASGITransport(app=fastapi_app)
    async with httpx.AsyncClient(transport=transport,
                                  base_url="http://test") as client:
        res = await client.get("/approve.html")
    assert res.status_code == 200, f"got {res.status_code}: {res.text[:200]}"
    assert "text/html" in res.headers.get("content-type", "")
    body = res.text
    assert "Approve plan" in body or "approve" in body.lower(), \
        "approve.html doesn't look like the right page"
    assert "/api/approvals/" in body, \
        "approve.html should reference /api/approvals/{id}"
    print(f"  /approve.html served, {len(body)} bytes, "
          f"references /api/approvals/")


async def main() -> int:
    print("HITL approval gate verifier")
    try:
        await test_approve_page_served()
        await test_approve_path()
        await test_reject_path()
        await test_changes_path()
        await test_timeout_path()
    finally:
        await dispose_engine()
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

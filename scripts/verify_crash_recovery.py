"""Crash-recovery verification (no LLM, no real spend).

Exercises:
    1. serialize_messages round-trips pydantic blocks + plain dicts + str content.
    2. save_checkpoint writes JSONB into runs.messages_checkpoint correctly.
    3. load_checkpoint returns the same state we saved.
    4. mark_resumed bumps resumed_count and stamps resumed_at.
    5. find_orphan_runs picks ONLY rows with status='running' + checkpoint,
       within the resume window. Other states are ignored.
    6. resume_orphan_runs dispatches the right launcher calls with the
       right (run_id, trigger) args.
    7. publish_plan_handler dedups when a pending approval already exists
       for the run -- the demo-critical resume-safety property.

Self-cleans every row it inserts.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.orchestrator.checkpoint import (
    CheckpointState,
    load_checkpoint,
    mark_resumed,
    save_checkpoint,
    serialize_messages,
)
from app.orchestrator.host_tools import (
    HostContext,
    publish_plan_handler,
)
from app.orchestrator.resume import find_orphan_runs, resume_orphan_runs
from app.orchestrator.schemas import (
    CandidatePick,
    EmbarkInfo,
    PlanArtifact,
    TriggerRequest,
    VesselInfo,
)

configure_logging()

_INSERTED_RUN_IDS: list[str] = []
_INSERTED_APPROVAL_IDS: list[str] = []


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------

def _new_run_id(prefix: str) -> str:
    rid = f"{prefix}_{uuid.uuid4().hex[:6]}"
    _INSERTED_RUN_IDS.append(rid)
    return rid


def _sample_trigger_payload() -> dict:
    return {
        "type": "emergency",
        "vessel": {"id": "V001", "name": "MV Nordic Aurora",
                   "type": "Chemical Tanker", "flag": "BS"},
        "rank": "Chief Engineer",
        "embark": {"port": "Singapore", "port_code": "SGSIN",
                   "country": "Singapore", "date": "2026-06-02"},
    }


async def _insert_run(
    *, status: str, with_checkpoint: bool,
    age_hours: float = 0.0,
) -> str:
    run_id = _new_run_id(f"cr_{status}")
    trigger = _sample_trigger_payload()
    msgs_json = json.dumps([{"role": "user", "content": "hello"}])
    # Compute the synthetic created_at in Python and bind it as a real
    # datetime. asyncpg validates bind types client-side and rejects str
    # for an interval cast (same gotcha as the flights migration).
    created_at = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    async with session_scope() as session:
        await session.execute(
            text(
                """
                INSERT INTO runs (id, trigger_type, trigger_payload, status,
                                  created_at, updated_at,
                                  messages_checkpoint, step_checkpoint,
                                  in_tokens_checkpoint, out_tokens_checkpoint)
                VALUES (:id, 'emergency', CAST(:p AS json), :st,
                        :ts, :ts,
                        CASE WHEN :with_cp THEN CAST(:msgs AS jsonb) ELSE NULL END,
                        CASE WHEN :with_cp THEN 3 ELSE NULL END,
                        CASE WHEN :with_cp THEN 1000 ELSE NULL END,
                        CASE WHEN :with_cp THEN 200 ELSE NULL END)
                """
            ),
            {
                "id": run_id,
                "p": json.dumps(trigger),
                "st": status,
                "ts": created_at,
                "with_cp": with_checkpoint,
                "msgs": msgs_json,
            },
        )
        await session.commit()
    return run_id


async def _cleanup() -> None:
    if not _INSERTED_RUN_IDS:
        return
    async with session_scope() as session:
        for aid in _INSERTED_APPROVAL_IDS:
            await session.execute(
                text("DELETE FROM approvals WHERE id = :id"), {"id": aid}
            )
        for rid in _INSERTED_RUN_IDS:
            await session.execute(
                text("DELETE FROM approvals WHERE run_id = :rid"), {"rid": rid}
            )
            await session.execute(
                text("DELETE FROM audit_log WHERE run_id = :rid"), {"rid": rid}
            )
            await session.execute(
                text("DELETE FROM runs WHERE id = :rid"), {"rid": rid}
            )
        await session.commit()


# ---------------------------------------------------------------------------
# A minimal fake "pydantic block" to test serialize_messages without
# actually calling Claude. Real anthropic content blocks have model_dump().
# ---------------------------------------------------------------------------

@dataclass
class _FakeBlock:
    type: str
    text: str | None = None
    name: str | None = None
    input: dict | None = None
    id: str | None = None

    def model_dump(self, mode: str = "json") -> dict:
        return {k: v for k, v in self.__dict__.items() if v is not None}


# ---------------------------------------------------------------------------
# Test 1: serialize_messages
# ---------------------------------------------------------------------------

def test_serialize_messages() -> None:
    print("\n--- Test 1: serialize_messages round-trips mixed content ---")
    msgs = [
        {"role": "user", "content": "plain string content"},
        {"role": "assistant", "content": [
            _FakeBlock(type="text", text="thinking..."),
            _FakeBlock(type="tool_use", id="tu_1", name="read_memory",
                       input={"kind": "procedural"}),
        ]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu_1", "content": "{}"},
        ]},
    ]
    out = serialize_messages(msgs)
    assert len(out) == 3
    assert out[0] == {"role": "user", "content": "plain string content"}
    assert out[1]["role"] == "assistant"
    assert out[1]["content"][0] == {"type": "text", "text": "thinking..."}
    assert out[1]["content"][1]["type"] == "tool_use"
    assert out[1]["content"][1]["name"] == "read_memory"
    assert out[2]["content"][0]["type"] == "tool_result"
    # Round trip: should be JSON-serialisable.
    encoded = json.dumps(out)
    decoded = json.loads(encoded)
    assert decoded == out
    print(f"  3 messages serialised cleanly, JSON round-trip OK "
          f"({len(encoded)} bytes)")


# ---------------------------------------------------------------------------
# Test 2 + 3: save_checkpoint / load_checkpoint
# ---------------------------------------------------------------------------

async def test_save_load_checkpoint() -> None:
    print("\n--- Test 2+3: save_checkpoint then load_checkpoint ---")
    run_id = await _insert_run(status="running", with_checkpoint=False)
    messages = [
        {"role": "user", "content": "kickoff"},
        {"role": "assistant", "content": [
            _FakeBlock(type="text", text="planning"),
        ]},
    ]
    await save_checkpoint(
        run_id, messages=messages, step=2,
        in_tokens=1234, out_tokens=56,
    )

    state = await load_checkpoint(run_id)
    assert state is not None, "expected a checkpoint to exist"
    assert state.step == 2
    assert state.in_tokens == 1234
    assert state.out_tokens == 56
    assert len(state.messages) == 2
    assert state.messages[0]["content"] == "kickoff"
    assert state.messages[1]["content"][0]["type"] == "text"
    print(f"  saved + loaded: step={state.step}, "
          f"tokens=({state.in_tokens}/{state.out_tokens}), "
          f"messages={len(state.messages)}")


# ---------------------------------------------------------------------------
# Test 4: mark_resumed
# ---------------------------------------------------------------------------

async def test_mark_resumed() -> None:
    print("\n--- Test 4: mark_resumed bumps counter ---")
    run_id = await _insert_run(status="running", with_checkpoint=True)
    n1 = await mark_resumed(run_id)
    n2 = await mark_resumed(run_id)
    assert n1 == 1, f"first call should be 1, got {n1}"
    assert n2 == 2, f"second call should be 2, got {n2}"
    async with session_scope() as session:
        row = (await session.execute(
            text("SELECT resumed_at FROM runs WHERE id = :rid"),
            {"rid": run_id},
        )).first()
    assert row.resumed_at is not None
    print(f"  resumed_count bumped 0 -> 1 -> 2; resumed_at stamped")


# ---------------------------------------------------------------------------
# Test 5: find_orphan_runs filters correctly
# ---------------------------------------------------------------------------

async def test_find_orphan_runs_filtering() -> None:
    print("\n--- Test 5: find_orphan_runs picks only resumable runs ---")
    eligible = await _insert_run(status="running", with_checkpoint=True)
    no_checkpoint = await _insert_run(status="running", with_checkpoint=False)
    done = await _insert_run(status="plan_published", with_checkpoint=True)
    failed = await _insert_run(status="failed", with_checkpoint=True)
    old = await _insert_run(status="running", with_checkpoint=True,
                             age_hours=48)  # outside 24h window

    rows = await find_orphan_runs()
    ids = {r["run_id"] for r in rows}
    assert eligible in ids, f"eligible run {eligible} missing"
    assert no_checkpoint not in ids, "should skip runs without checkpoint"
    assert done not in ids, "should skip plan_published runs"
    assert failed not in ids, "should skip failed runs"
    assert old not in ids, "should skip runs older than 24h"
    print(f"  found {len(rows)} eligible (incl. {eligible}); correctly "
          f"excluded no-checkpoint, plan_published, failed, and >24h-old")


# ---------------------------------------------------------------------------
# Test 6: resume_orphan_runs dispatches launcher with right args
# ---------------------------------------------------------------------------

async def test_resume_orphan_runs_dispatch() -> None:
    print("\n--- Test 6: resume_orphan_runs calls launcher per orphan ---")
    rid1 = await _insert_run(status="running", with_checkpoint=True)
    rid2 = await _insert_run(status="running", with_checkpoint=True)

    captured: list[tuple[str, TriggerRequest]] = []

    async def fake_launcher(run_id: str, trigger: TriggerRequest) -> None:
        captured.append((run_id, trigger))
        # Don't actually do anything; just record we were called.

    resumed = await resume_orphan_runs(launcher=fake_launcher)
    # Give the asyncio.create_task fire-and-forget a tick to actually run.
    await asyncio.sleep(0.1)

    captured_ids = {r for r, _ in captured}
    assert rid1 in captured_ids and rid2 in captured_ids, \
        f"missing: {captured_ids}"
    assert rid1 in resumed and rid2 in resumed
    # All triggers parsed correctly.
    for _, trigger in captured:
        assert trigger.vessel.id == "V001"
        assert trigger.rank == "Chief Engineer"
    print(f"  dispatched {len(captured)} launcher calls; "
          f"each with a valid TriggerRequest")


# ---------------------------------------------------------------------------
# Test 7: publish_plan dedup on resume
# ---------------------------------------------------------------------------

def _make_plan(run_id: str) -> PlanArtifact:
    trigger = TriggerRequest(
        type="emergency",
        vessel=VesselInfo(id="V001", name="MV Nordic Aurora",
                          type="Chemical Tanker", flag="BS"),
        rank="Chief Engineer",
        embark=EmbarkInfo(port="Singapore", port_code="SGSIN",
                          country="Singapore", date=date(2026, 6, 2)),
    )
    return PlanArtifact(
        run_id=run_id, trigger=trigger,
        candidate=CandidatePick(
            mariner_id="M001", name="Juan Dela Cruz",
            nationality="Philippines", rank_score=0.88,
            rationale="Top of shortlist.",
        ),
        compliance={"run_id": run_id, "overall_status": "warnings_only"},
        itinerary={"run_id": run_id, "final_status": "rebooked"},
        port_docs={"run_id": run_id, "port_exists": True},
        notifications={"run_id": run_id, "dispatched": []},
    )


async def test_publish_plan_resume_dedup() -> None:
    print("\n--- Test 7: publish_plan dedups when pending approval exists ---")
    # Tight HITL timeout so the handler returns quickly when we approve.
    import os
    os.environ["HITL_APPROVAL_TIMEOUT_SECONDS"] = "30"
    os.environ["HITL_APPROVAL_POLL_INTERVAL_SECONDS"] = "0.3"
    from app.settings import get_settings
    get_settings.cache_clear()

    run_id = await _insert_run(status="running", with_checkpoint=False)
    plan = _make_plan(run_id)
    ctx = HostContext(run_id=run_id)

    # First call: simulates the original publish_plan invocation that
    # crashed mid-poll. We don't run the handler to completion; we just
    # create the pending approval row that the handler would have made.
    pre_approval_id = f"approval_{run_id}_orig"
    _INSERTED_APPROVAL_IDS.append(pre_approval_id)
    async with session_scope() as session:
        await session.execute(
            text(
                """
                INSERT INTO approvals (id, run_id, artifact, status)
                VALUES (:id, :rid, CAST(:p AS json), 'pending')
                """
            ),
            {"id": pre_approval_id, "rid": run_id,
             "p": json.dumps(plan.model_dump(mode="json"))},
        )
        await session.commit()
    print(f"  pre-seeded pending approval: {pre_approval_id}")

    # Now invoke the handler -- it should detect the pending approval
    # and reuse its id, NOT mint a new one. Launch it as a task; we'll
    # approve concurrently so the handler returns.
    handler_task = asyncio.create_task(
        publish_plan_handler({"plan": plan.model_dump(mode="json")}, ctx)
    )

    # Wait briefly then approve. The handler's poll catches it.
    await asyncio.sleep(0.5)
    async with session_scope() as session:
        await session.execute(
            text(
                """
                UPDATE approvals SET status='approved', decision='approve',
                                     decided_at=now()
                WHERE id = :id
                """
            ),
            {"id": pre_approval_id},
        )
        await session.commit()

    result_str = await asyncio.wait_for(handler_task, timeout=15.0)
    result = json.loads(result_str)
    print(f"  handler returned: status={result['status']}, "
          f"approval_id={result['approval_id']}")
    assert result["approval_id"] == pre_approval_id, (
        f"resume should reuse {pre_approval_id}, "
        f"not mint {result['approval_id']}"
    )
    assert result["status"] == "approved"

    # Verify there's still only ONE approval row for this run -- no dup.
    async with session_scope() as session:
        n = (await session.execute(
            text("SELECT COUNT(*) FROM approvals WHERE run_id = :rid"),
            {"rid": run_id},
        )).scalar_one()
    assert n == 1, f"expected 1 approval row, got {n}"
    print(f"  approvals table still has exactly 1 row for {run_id} (no dup)")


async def main() -> int:
    print("Crash-recovery verifier")
    try:
        test_serialize_messages()
        await test_save_load_checkpoint()
        await test_mark_resumed()
        await test_find_orphan_runs_filtering()
        await test_resume_orphan_runs_dispatch()
        await test_publish_plan_resume_dedup()
    finally:
        await _cleanup()
        await dispose_engine()
    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

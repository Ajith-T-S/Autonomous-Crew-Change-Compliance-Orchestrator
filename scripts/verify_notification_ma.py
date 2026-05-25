"""Phase 3 verifier -- Notification & Escalation on Managed Agents.

Sends a batch of 3 pre-composed messages (master/ops/mariner) and
verifies the agent dispatches each via send_message with the documented
idempotency-key format `{run_id}:notify:{step_id}`.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid

# Windows cp1252 codec safety -- the agent may emit unicode in summaries.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

import anthropic
import httpx
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.managed_agents.agents import build_notification_agent
from app.managed_agents.session_runner import SessionRunnerError, run_session
from app.settings import get_settings
from app.specialists.runner import parse_final
from app.specialists.schemas import (
    NotificationBrief,
    NotificationItem,
    NotificationResult,
    SlaTimerSpec,
)

configure_logging()

MAILHOG_API = "http://localhost:8025/api/v1/messages"

_RUN_ID = f"verify_notif_ma_{uuid.uuid4().hex[:6]}"

SAMPLE_BRIEF = NotificationBrief(
    run_id=_RUN_ID,
    messages=[
        NotificationItem(
            step_id="master_briefing",
            to="master.nordic.aurora@demo-shipping.example",
            audience="master",
            subject=f"[CCO {_RUN_ID}] Crew change inbound: CE at Singapore",
            body=("Captain,\n\nRelief Chief Engineer Juan Dela Cruz "
                  "(M001) will sign on at Singapore on 2026-06-02.\n"),
            template_id="master_briefing",
        ),
        NotificationItem(
            step_id="ops_update",
            to="ops@demo-shipping.example",
            audience="ops",
            subject=f"[CCO {_RUN_ID}] MV Nordic Aurora CE crew-change finalised",
            body="FYI -- M001 routed MNL->SIN for 2026-06-02 embark.\n",
            template_id="ops_update",
        ),
        NotificationItem(
            step_id="mariner_confirmation",
            to="juan.dela.cruz@demo-shipping.example",
            audience="mariner",
            subject=f"[CCO {_RUN_ID}] Your assignment: MV Nordic Aurora",
            body="Hello Juan,\n\nYou're confirmed on MV Nordic Aurora as CE.\n",
            template_id="mariner_confirmation",
        ),
    ],
    sla_timers=[
        SlaTimerSpec(
            message_step_id="master_briefing",
            due_in_hours=24,
            kind="ack",
        ),
    ],
)


def render_user_message(brief: NotificationBrief) -> str:
    schema = NotificationResult.model_json_schema()
    return (
        f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
        "When all messages are dispatched and timers recorded, respond "
        "with a single JSON object that validates against the schema "
        "below. Do NOT wrap in markdown fences. Do NOT add prose.\n\n"
        f"Result schema:\n{json.dumps(schema, indent=2)}"
    )


async def preflight() -> None:
    s = get_settings()
    if not (s.anthropic_api_key and s.anthropic_environment_id
            and s.anthropic_environment_key):
        print("FAIL: env vars missing", file=sys.stderr); sys.exit(2)
    # MailHog reachable?
    try:
        async with httpx.AsyncClient(timeout=3.0) as c:
            r = await c.get(MAILHOG_API)
            r.raise_for_status()
    except Exception as exc:
        print(f"FAIL: MailHog not reachable at {MAILHOG_API}: {exc}",
              file=sys.stderr); sys.exit(2)
    print(f"  mailhog: OK")
    print(f"  run_id: {_RUN_ID}")


async def _count_db_rows() -> tuple[int, int]:
    """Return (messages_count, audit_log_count) for this verifier's run_id."""
    async with session_scope() as session:
        msg_n = (await session.execute(
            text("SELECT COUNT(*) FROM messages WHERE run_id = :rid"),
            {"rid": _RUN_ID},
        )).scalar_one()
        audit_n = (await session.execute(
            text("SELECT COUNT(*) FROM audit_log WHERE run_id = :rid"),
            {"rid": _RUN_ID},
        )).scalar_one()
    return int(msg_n), int(audit_n)


async def _mailhog_count_for_run() -> int:
    async with httpx.AsyncClient(timeout=5.0) as c:
        r = await c.get(MAILHOG_API)
        msgs = r.json()
    return sum(
        1 for m in msgs
        if m.get("Content", {}).get("Headers", {}).get("X-CCO-Run-Id") == [_RUN_ID]
    )


async def main() -> int:
    print("=== Phase 3 verifier: Notification on Managed Agents ===\n")
    print("=== Pre-flight ===")
    await preflight()
    print()

    s = get_settings()
    client = anthropic.AsyncAnthropic(api_key=s.anthropic_api_key)
    agent = None
    session_id = None
    exit_code = 1
    t0 = time.monotonic()

    try:
        print("=== 1. Create Notification agent (Haiku) ===")
        agent = await build_notification_agent(client)
        print(f"  agent.id: {agent.id}\n")

        print("=== 2. Run session ===")
        try:
            result = await run_session(
                client=client, agent_id=agent.id,
                environment_id=s.anthropic_environment_id,
                user_text=render_user_message(SAMPLE_BRIEF),
                metadata={"run_id": _RUN_ID, "purpose": "verify_notification_ma"},
                max_wait_sec=180,
            )
        except SessionRunnerError as exc:
            print(f"FAIL: {exc}", file=sys.stderr); return 1
        session_id = result.session_id
        print(f"  session.id:     {session_id}")
        print(f"  events:         {result.event_count}")
        print(f"  tool_use count: {result.tool_use_count}")
        print(f"  elapsed:        {result.elapsed_sec:.1f}s\n")

        if not result.truly_idle or result.timed_out:
            print("FAIL: session didn't complete", file=sys.stderr); return 1

        print("=== 3. Parse final text ===")
        parsed: NotificationResult = parse_final(  # type: ignore[assignment]
            result.final_text, NotificationResult
        )
        print(f"  dispatched: {len(parsed.dispatched)}")
        for d in parsed.dispatched:
            print(f"    - {d.step_id}: status={d.status}, "
                  f"idempotency_key={d.idempotency_key}")
        print(f"  sla_timers_scheduled: {len(parsed.sla_timers_scheduled)}")
        print(f"  summary: {parsed.summary[:100]}...\n")

        print("=== 4. Assertions ===")
        assert len(parsed.dispatched) == 3, (
            f"expected 3 dispatched, got {len(parsed.dispatched)}")
        print("  3 messages dispatched [ok]")

        # Idempotency key format: {run_id}:notify:{step_id}
        for d in parsed.dispatched:
            expected = f"{_RUN_ID}:notify:{d.step_id}"
            assert d.idempotency_key == expected, (
                f"key mismatch: {d.idempotency_key} vs expected {expected}")
        print("  idempotency keys match {run_id}:notify:{step_id} format [ok]")

        # All actually written to DB
        msg_n, audit_n = await _count_db_rows()
        print(f"  DB rows: messages={msg_n}, audit_log={audit_n}")
        assert msg_n == 3 and audit_n == 3, (
            f"expected 3 each in DB, got msg={msg_n} audit={audit_n}")
        print("  DB has 3 messages + 3 audit_log rows for this run [ok]")

        # MailHog inbox has 3 emails tagged with our X-CCO-Run-Id
        mh_n = await _mailhog_count_for_run()
        print(f"  MailHog: {mh_n} emails with X-CCO-Run-Id={_RUN_ID}")
        assert mh_n == 3, f"expected 3 mailhog emails, got {mh_n}"
        print("  MailHog inbox has 3 emails for this run [ok]")

        # SLA timer echoed back
        assert len(parsed.sla_timers_scheduled) == 1, (
            f"expected 1 SLA timer, got {len(parsed.sla_timers_scheduled)}")
        print("  1 SLA timer recorded [ok]")

        elapsed = time.monotonic() - t0
        print(f"\n=== VERIFIER PASSED  (wall: {elapsed:.1f}s) ===")
        exit_code = 0
    finally:
        print("\n=== Cleanup ===")
        if session_id:
            try:
                await client.beta.sessions.archive(session_id)
                print(f"  archived session {session_id}")
            except Exception as exc:  # noqa: BLE001
                print(f"  session archive failed: {exc}")
        if agent:
            try:
                await client.beta.agents.archive(agent.id)
                print(f"  archived agent {agent.id}")
            except Exception as exc:  # noqa: BLE001
                print(f"  agent archive failed: {exc}")
        await dispose_engine()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

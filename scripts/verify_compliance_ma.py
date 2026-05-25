"""Phase 3 verifier -- Compliance on Managed Agents.

Demo scenario: check M001 (clean) + M002 (expired STCW). Expected:
    - Agent calls lookup_mariner, check_mariner, check_visa for each
    - M002 has 'stcw' blocker; agent autonomously sends chase email
      via send_message (side-effecting!)
    - Overall status = 'blockers_exist'
    - DB has 1 message + 1 audit_log row (the chase email)
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from datetime import date

# Windows cp1252 codec safety -- the agent may emit unicode in summaries.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

import anthropic
import httpx
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.managed_agents.agents import build_compliance_agent
from app.managed_agents.session_runner import SessionRunnerError, run_session
from app.settings import get_settings
from app.specialists.runner import parse_final
from app.specialists.schemas import ComplianceBrief, ComplianceResult

configure_logging()

_RUN_ID = f"verify_compl_ma_{uuid.uuid4().hex[:6]}"

SAMPLE_BRIEF = ComplianceBrief(
    run_id=_RUN_ID,
    mariner_ids=["M001", "M002"],
    target_embark_date=date(2026, 6, 1),
    target_port="Singapore",
    target_port_country="Singapore",
    chase_recipient_email="crewing@demo-shipping.example",
    actually_send_chase=True,
)


def render_user_message(brief: ComplianceBrief) -> str:
    schema = ComplianceResult.model_json_schema()
    return (
        f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
        "When you have finished evaluating every mariner and dispatching "
        "any required chase emails, respond with a single JSON object "
        "that validates against the schema below. No markdown fences, "
        "no prose around the JSON.\n\n"
        f"Result schema:\n{json.dumps(schema, indent=2)}"
    )


async def preflight() -> None:
    s = get_settings()
    if not (s.anthropic_api_key and s.anthropic_environment_id
            and s.anthropic_environment_key):
        print("FAIL: env vars missing", file=sys.stderr); sys.exit(2)
    async with session_scope() as session:
        m1 = (await session.execute(text("SELECT name FROM mariners WHERE id='M001'"))).first()
        m2 = (await session.execute(text("SELECT name FROM mariners WHERE id='M002'"))).first()
        c2 = (await session.execute(text(
            "SELECT status FROM certificates WHERE mariner_id='M002' AND kind='stcw'"
        ))).first()
    if not (m1 and m2 and c2 and c2.status == 'expired'):
        print(f"FAIL: seed must have M001, M002, and M002 STCW=expired", file=sys.stderr)
        sys.exit(2)
    print(f"  postgres: M001={m1.name}, M002={m2.name}, M002 STCW=expired [ok]")
    print(f"  run_id: {_RUN_ID}")


async def main() -> int:
    print("=== Phase 3 verifier: Compliance on Managed Agents ===\n")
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
        print("=== 1. Create Compliance agent ===")
        agent = await build_compliance_agent(client)
        print(f"  agent.id: {agent.id}\n")

        print("=== 2. Run session (expect 2 mariners x ~3 tool calls + chase) ===")
        try:
            result = await run_session(
                client=client, agent_id=agent.id,
                environment_id=s.anthropic_environment_id,
                user_text=render_user_message(SAMPLE_BRIEF),
                metadata={"run_id": _RUN_ID, "purpose": "verify_compliance_ma"},
                max_wait_sec=360,  # compliance is multi-step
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
        parsed: ComplianceResult = parse_final(  # type: ignore[assignment]
            result.final_text, ComplianceResult
        )
        print(f"  overall_status:  {parsed.overall_status}")
        print(f"  per_mariner: {len(parsed.per_mariner)}")
        for m in parsed.per_mariner:
            print(f"    {m.mariner_id} (exists={m.mariner_exists}): "
                  f"blockers={m.blockers}, warnings={m.warnings}, "
                  f"chases={len(m.chase_actions)}")
        print(f"  summary: {parsed.summary[:120]}...\n")

        print("=== 4. Assertions ===")
        m001 = next((m for m in parsed.per_mariner if m.mariner_id == "M001"), None)
        m002 = next((m for m in parsed.per_mariner if m.mariner_id == "M002"), None)
        assert m001 is not None and m002 is not None, "both M001 and M002 expected"
        print("  both M001 and M002 in result [ok]")

        # M002 should have stcw blocker
        assert any("stcw" in b.lower() for b in m002.blockers), (
            f"M002 expected 'stcw' blocker, got {m002.blockers}")
        print("  M002 has 'stcw' blocker [ok]")

        # Agent should have planned at least one chase for M002
        assert len(m002.chase_actions) >= 1, (
            f"M002 expected >=1 chase action, got {len(m002.chase_actions)}")
        print(f"  M002 chase_actions: {len(m002.chase_actions)} [ok]")

        # Overall status = blockers_exist
        assert parsed.overall_status == "blockers_exist", (
            f"expected overall_status=blockers_exist, got {parsed.overall_status}")
        print("  overall_status='blockers_exist' [ok]")

        # Chase idempotency key format
        for chase in m002.chase_actions:
            assert chase.idempotency_key.startswith(f"{_RUN_ID}:chase:"), (
                f"bad idempotency_key: {chase.idempotency_key}")
        print(f"  chase idempotency keys match {{run_id}}:chase:* format [ok]")

        # DB has the chase emails written
        async with session_scope() as session:
            msg_n = (await session.execute(
                text("SELECT COUNT(*) FROM messages WHERE run_id = :rid"),
                {"rid": _RUN_ID},
            )).scalar_one()
        print(f"  DB has {msg_n} messages for run_id={_RUN_ID}")
        assert msg_n >= 1, "expected >= 1 chase email in DB"
        print("  >=1 chase email in DB [ok]")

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

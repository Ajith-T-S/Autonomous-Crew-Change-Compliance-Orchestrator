"""Phase 3 verifier -- Port & Immigration on Managed Agents.

Demo scenario: Filipino mariner at SGSIN. Expected behaviour:
    - Agent calls get_port_brief("SGSIN", "Philippines")
    - The yellow fever rule (P002, scoped to Brazil/Nigeria/Angola) is
      filtered out by the tool
    - Agent returns a PortImmigrationResult naming P001, P003, P004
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
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.managed_agents.agents import build_port_immigration_agent
from app.managed_agents.session_runner import SessionRunnerError, run_session
from app.settings import get_settings
from app.specialists.runner import parse_final
from app.specialists.schemas import PortImmigrationBrief, PortImmigrationResult

configure_logging()


SAMPLE_BRIEF = PortImmigrationBrief(
    run_id=f"verify_port_imm_ma_{uuid.uuid4().hex[:6]}",
    target_port_code="SGSIN",
    target_port="Singapore",
    nationality="Philippines",
    embark_date=date(2026, 6, 2),
)


def render_user_message(brief: PortImmigrationBrief) -> str:
    schema = PortImmigrationResult.model_json_schema()
    return (
        f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
        "When you have completed the port brief, respond with a single "
        "JSON object that validates against the schema below. Do NOT "
        "wrap in markdown fences. Do NOT add prose around it.\n\n"
        f"Result schema:\n{json.dumps(schema, indent=2)}"
    )


async def preflight() -> None:
    s = get_settings()
    if not (s.anthropic_api_key and s.anthropic_environment_id
            and s.anthropic_environment_key):
        print("FAIL: ANTHROPIC_API_KEY + ENVIRONMENT_ID + ENVIRONMENT_KEY "
              "required in .env", file=sys.stderr)
        sys.exit(2)
    async with session_scope() as session:
        n = (await session.execute(
            text("SELECT COUNT(*) FROM port_rules WHERE port_code = 'SGSIN'")
        )).scalar_one()
    if n < 1:
        print(f"FAIL: no SGSIN port rules seeded (found {n}). "
              f"Run .\\make.ps1 seed.", file=sys.stderr)
        sys.exit(2)
    print(f"  postgres: {n} SGSIN port rules")
    print(f"  env_id: {s.anthropic_environment_id}")


async def main() -> int:
    print("=== Phase 3 verifier: Port & Immigration on Managed Agents ===\n")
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
        print("=== 1. Create Port & Immigration agent ===")
        agent = await build_port_immigration_agent(client)
        print(f"  agent.id: {agent.id}\n")

        print("=== 2. Run session ===")
        try:
            result = await run_session(
                client=client, agent_id=agent.id,
                environment_id=s.anthropic_environment_id,
                user_text=render_user_message(SAMPLE_BRIEF),
                metadata={"run_id": SAMPLE_BRIEF.run_id,
                          "purpose": "verify_port_immigration_ma"},
                max_wait_sec=180,
            )
        except SessionRunnerError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1
        session_id = result.session_id
        print(f"  session.id:     {session_id}")
        print(f"  events:         {result.event_count}")
        print(f"  tool_use count: {result.tool_use_count}")
        print(f"  elapsed:        {result.elapsed_sec:.1f}s")
        print(f"  truly_idle:     {result.truly_idle}\n")

        if not result.truly_idle or result.timed_out:
            print("FAIL: session didn't complete cleanly", file=sys.stderr)
            return 1

        print("=== 3. Parse final text ===")
        parsed: PortImmigrationResult = parse_final(  # type: ignore[assignment]
            result.final_text, PortImmigrationResult
        )
        print(f"  port_code:           {parsed.target_port_code}")
        print(f"  nationality:         {parsed.nationality}")
        print(f"  port_exists:         {parsed.port_exists}")
        print(f"  required_documents:  "
              f"{[(d.rule_id, d.kind) for d in parsed.required_documents]}")
        print(f"  restrictions:        "
              f"{[(r.rule_id, r.kind) for r in parsed.restrictions]}")
        print(f"  summary: {parsed.summary[:100]}...\n")

        print("=== 4. Assertions ===")
        all_ids = (
            [d.rule_id for d in parsed.required_documents]
            + [r.rule_id for r in parsed.restrictions]
        )
        assert "P002" not in all_ids, (
            f"yellow fever rule P002 must NOT appear for a PH mariner; "
            f"got {all_ids}"
        )
        print("  P002 (yellow fever) NOT in result for PH mariner [ok]")
        assert parsed.port_exists is True
        print("  port_exists=True [ok]")
        assert parsed.target_port_code == "SGSIN"
        print("  port_code echoed [ok]")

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

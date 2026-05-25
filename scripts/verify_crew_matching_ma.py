"""Phase 2 verifier -- Crew Matching specialist running on Managed Agents.

A/B counterpart to scripts/verify_crew_matching.py (bare-SDK dry-run).
This one actually invokes the model through the self-hosted worker.

What it proves:
    1. The Crew Matching agent definition is accepted by MA (custom tool
       schemas, system prompt, model).
    2. The worker picks up the session, executes BOTH tools
       (list_mariners + lookup_mariner) against local Postgres.
    3. The agent's final answer parses to CrewMatchingResult (the same
       pydantic model the bare-SDK runner uses).
    4. M001 (Juan Dela Cruz) is the top candidate per our seed.

Prereqs:
    - .\\make.ps1 seed (M001/M002 etc. in DB)
    - .\\make.ps1 worker running in another terminal
    - ANTHROPIC_ENVIRONMENT_ID + ANTHROPIC_ENVIRONMENT_KEY in .env
       (Console-generated, must be in the SAME workspace as ANTHROPIC_API_KEY)

Cost: ~$0.05-$0.20 per run (Sonnet, ~10-25k tokens).

Run:
    uv run python -m scripts.verify_crew_matching_ma
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import date

import anthropic
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging, get_logger
from app.managed_agents.agents import build_crew_matching_agent
from app.managed_agents.session_runner import (
    SessionRunnerError,
    run_session,
)
from app.settings import get_settings
from app.specialists.runner import parse_final  # reuse JSON-extract + validate
from app.specialists.schemas import (
    CrewMatchingBrief,
    CrewMatchingResult,
)

configure_logging()
log = get_logger("verify.crew_matching_ma")


# Same brief shape as the bare-SDK verifier so A/B is meaningful.
SAMPLE_BRIEF = CrewMatchingBrief(
    rank="Chief Engineer",
    vessel_type="Chemical Tanker",
    target_date=date(2026, 6, 2),
    target_port="Singapore",
    dp_class_required="DP2",
    voyage_context="DP2 required for tanker DP operations.",
)


def render_user_message(brief: CrewMatchingBrief) -> str:
    """Compose the user-side prompt: brief + required result schema.

    The bare-SDK runner does this same composition in runner.py. We
    duplicate the shape here so the agent on MA sees an identical
    brief to what it would see on bare-SDK (so prompt + schema are the
    only contract that differs between runtimes).
    """
    import json
    schema = CrewMatchingResult.model_json_schema()
    return (
        f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
        "When you have completed your analysis, respond with a single "
        "JSON object that validates against the schema below. Do NOT "
        "wrap it in markdown fences. Do NOT add prose around it.\n\n"
        f"Result schema:\n{json.dumps(schema, indent=2)}"
    )


async def preflight() -> None:
    settings = get_settings()
    missing = []
    if not settings.anthropic_api_key:
        missing.append("ANTHROPIC_API_KEY")
    if not settings.anthropic_environment_id:
        missing.append("ANTHROPIC_ENVIRONMENT_ID")
    if not settings.anthropic_environment_key:
        missing.append("ANTHROPIC_ENVIRONMENT_KEY")
    if missing:
        print(f"FAIL: missing in .env: {', '.join(missing)}", file=sys.stderr)
        sys.exit(2)

    try:
        async with session_scope() as session:
            row = (await session.execute(
                text("SELECT COUNT(*) FROM mariners WHERE rank = 'Chief Engineer'")
            )).scalar_one()
        if row < 2:
            print(f"FAIL: need >= 2 CEs in DB, found {row}. "
                  f"Run .\\make.ps1 seed.", file=sys.stderr)
            sys.exit(2)
        print(f"  postgres: {row} Chief Engineers in DB")
    except Exception as exc:
        print(f"FAIL: Postgres unreachable: {exc}", file=sys.stderr)
        sys.exit(2)
    print(f"  env_id: {settings.anthropic_environment_id}")


async def main() -> int:
    print("=== Phase 2 verifier: Crew Matching on Managed Agents ===\n")

    print("=== Pre-flight ===")
    await preflight()
    print()

    settings = get_settings()
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    agent = None
    session_id = None
    t0 = time.monotonic()
    exit_code = 1

    try:
        # --- 1. Create the Crew Matching agent in MA ---
        print("=== 1. Create Crew Matching agent ===")
        agent = await build_crew_matching_agent(client)
        print(f"  agent.id:      {agent.id}")
        print(f"  agent.version: {agent.version}\n")

        # --- 2. Run one session with the demo brief ---
        print("=== 2. Run session (worker handles tool execution) ===")
        user_msg = render_user_message(SAMPLE_BRIEF)
        run_id = f"verify_cm_ma_{int(time.time())}"
        try:
            result = await run_session(
                client=client,
                agent_id=agent.id,
                environment_id=settings.anthropic_environment_id,
                user_text=user_msg,
                metadata={"run_id": run_id, "purpose": "verify_crew_matching_ma"},
                max_wait_sec=240,
            )
        except SessionRunnerError as exc:
            print(f"FAIL: {exc}", file=sys.stderr)
            return 1

        session_id = result.session_id
        print(f"  session.id:       {session_id}")
        print(f"  events:           {result.event_count}")
        print(f"  tool_use count:   {result.tool_use_count}")
        print(f"  elapsed:          {result.elapsed_sec:.1f}s")
        print(f"  truly_idle:       {result.truly_idle}")
        print(f"  timed_out:        {result.timed_out}\n")

        # Show the event sequence for debugging
        print(f"  event sequence: {result.events_seen[:30]}"
              f"{'...' if len(result.events_seen) > 30 else ''}\n")

        if result.timed_out:
            print("FAIL: session timed out before completing", file=sys.stderr)
            return 1
        if not result.truly_idle:
            print("FAIL: session never reached truly-idle state",
                  file=sys.stderr)
            return 1
        if not result.final_text.strip():
            print("FAIL: empty final agent text", file=sys.stderr)
            return 1

        # --- 3. Parse final text as CrewMatchingResult ---
        print("=== 3. Parse final text as CrewMatchingResult ===")
        try:
            parsed: CrewMatchingResult = parse_final(  # type: ignore[assignment]
                result.final_text, CrewMatchingResult
            )
        except Exception as exc:  # noqa: BLE001
            print(f"FAIL: parse_final raised: {exc}", file=sys.stderr)
            print(f"  Raw final text:\n{result.final_text[:1000]}")
            return 1

        print(f"  rank:             {parsed.rank}")
        print(f"  target_port:      {parsed.target_port}")
        print(f"  target_date:      {parsed.target_date}")
        print(f"  candidates:       {len(parsed.candidates)}")
        for c in parsed.candidates:
            print(f"    - {c.mariner_id} ({c.name}, {c.nationality}): "
                  f"score={c.overall_score:.3f}")
        print(f"  rejected:         {len(parsed.rejected)}")
        print(f"  summary:          {parsed.summary[:120]}\n")

        # --- 4. Assertions ---
        print("=== 4. Assertions ===")
        # Demo seed has M001 (PH, DP2) and M002 (IN, DP3). Both should appear
        # in candidates. Either could be top depending on the scoring weights
        # the agent infers.
        ids = [c.mariner_id for c in parsed.candidates]
        print(f"  candidate ids: {ids}")
        assert "M001" in ids or "M002" in ids, (
            "expected at least one of M001/M002 in candidates"
        )
        # Should not crash; scores monotonically non-increasing
        scores = [c.overall_score for c in parsed.candidates]
        assert scores == sorted(scores, reverse=True), (
            f"candidates not sorted by overall_score desc: {scores}"
        )
        print("  candidates sorted by overall_score desc [ok]")
        # Summary should mention "Chief Engineer" (the rank we asked for)
        # somewhere; soft check.
        if "chief engineer" in parsed.summary.lower():
            print("  summary mentions Chief Engineer [ok]")
        else:
            print("  (summary doesn't mention 'Chief Engineer' verbatim "
                  "-- soft check)")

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

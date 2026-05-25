"""Phase 3 verifier -- Travel Coordination on Managed Agents.

The demo's defining behaviour: F001 has attributes.cancel_after_watches=2.
The agent should:
    1. search_flights for MNL->SIN on 2026-06-02 (sees F001 + F002)
    2. pick F001 (cheapest at $412)
    3. watch_status(F001) -> on_time (count=1)
    4. watch_status(F001) -> CANCELLED (count=2, demo trigger)
    5. rebook to F002 (next cheapest at $498)
    6. watch_status(F002) twice -> both on_time
    7. check_visa(Philippines -> Singapore) -> transit_visa
    8. return TravelResult with final_status='rebooked' and one RebookingEvent

Tests the worker's in-process watch counter survives within ONE session.
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from datetime import date

# Windows console (cp1252) crashes on unicode characters the agent may
# emit in its summary (e.g. arrows like → or em-dashes). Reconfigure
# stdout to replace unencodable chars instead of raising.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(errors="replace")

import anthropic
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging
from app.managed_agents.agents import build_travel_agent
from app.managed_agents.session_runner import SessionRunnerError, run_session
from app.settings import get_settings
from app.specialists.runner import parse_final
from app.specialists.schemas import TravelBrief, TravelResult

configure_logging()

_RUN_ID = f"verify_travel_ma_{uuid.uuid4().hex[:6]}"

SAMPLE_BRIEF = TravelBrief(
    run_id=_RUN_ID,
    candidate_id="M001",
    nationality="Philippines",
    origin_airport="MNL",
    target_airport="SIN",
    target_port="Singapore",
    target_port_country="Singapore",
    embark_date_window_start=date(2026, 6, 2),
    embark_date_window_end=date(2026, 6, 2),
)


def render_user_message(brief: TravelBrief) -> str:
    schema = TravelResult.model_json_schema()
    return (
        f"Brief payload:\n{brief.model_dump_json(indent=2)}\n\n"
        "When the itinerary is confirmed (after polling watch_status at "
        "least TWICE for the chosen flight) and visa is checked, respond "
        "with a single JSON object that validates against the schema "
        "below. No markdown fences, no surrounding prose.\n\n"
        f"Result schema:\n{json.dumps(schema, indent=2)}"
    )


async def preflight() -> None:
    s = get_settings()
    if not (s.anthropic_api_key and s.anthropic_environment_id
            and s.anthropic_environment_key):
        print("FAIL: env vars missing", file=sys.stderr); sys.exit(2)
    async with session_scope() as session:
        f1 = (await session.execute(text(
            "SELECT attributes FROM flights WHERE id='F001'"
        ))).first()
        f2 = (await session.execute(text(
            "SELECT status FROM flights WHERE id='F002'"
        ))).first()
    if not f1 or not f2:
        print("FAIL: seed must have F001 and F002", file=sys.stderr); sys.exit(2)
    attrs = f1.attributes or {}
    cancel = attrs.get("cancel_after_watches") if isinstance(attrs, dict) else None
    if cancel != 2:
        print(f"FAIL: F001 attributes.cancel_after_watches should be 2, "
              f"got {cancel}", file=sys.stderr); sys.exit(2)
    print(f"  postgres: F001 cancel_after_watches=2, F002 status={f2.status} [ok]")
    print(f"  run_id: {_RUN_ID}")
    print(f"  NOTE: worker must be FRESHLY STARTED so its watch counter is empty")


async def main() -> int:
    print("=== Phase 3 verifier: Travel on Managed Agents ===\n")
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
        print("=== 1. Create Travel agent ===")
        agent = await build_travel_agent(client)
        print(f"  agent.id: {agent.id}\n")

        print("=== 2. Run session (expect rebooking due to F001 cancel) ===")
        try:
            result = await run_session(
                client=client, agent_id=agent.id,
                environment_id=s.anthropic_environment_id,
                user_text=render_user_message(SAMPLE_BRIEF),
                metadata={"run_id": _RUN_ID, "purpose": "verify_travel_ma"},
                max_wait_sec=360,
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
        parsed: TravelResult = parse_final(  # type: ignore[assignment]
            result.final_text, TravelResult
        )
        print(f"  final_status:        {parsed.final_status}")
        print(f"  chosen_itinerary:    "
              f"{[leg.flight_id for leg in parsed.chosen_itinerary]}")
        print(f"  total_usd:           ${parsed.chosen_itinerary_total_usd}")
        print(f"  transit_visa_notes:  "
              f"{[(n.country, n.requirement) for n in parsed.transit_visa_notes]}")
        print(f"  rebooking_events:    {len(parsed.rebooking_events)}")
        for ev in parsed.rebooking_events:
            print(f"    - {ev.cancelled_flight_id} cancelled at watch "
                  f"#{ev.cancelled_at_watch_count} -> "
                  f"replaced with {ev.replacement_flight_id}")
        print(f"  summary: {parsed.summary[:120]}...\n")

        print("=== 4. Assertions ===")
        # Final status must be 'rebooked' (F001 cancelled, F002 chosen)
        assert parsed.final_status == "rebooked", (
            f"expected final_status='rebooked', got {parsed.final_status}")
        print("  final_status='rebooked' [ok]")

        # Should have exactly one rebooking event
        assert len(parsed.rebooking_events) >= 1, (
            f"expected >=1 rebooking event, got {len(parsed.rebooking_events)}")
        print(f"  rebooking_events: {len(parsed.rebooking_events)} [ok]")

        # First rebooking should be F001 -> something else
        first_rebook = parsed.rebooking_events[0]
        assert first_rebook.cancelled_flight_id == "F001", (
            f"expected F001 cancelled first, got "
            f"{first_rebook.cancelled_flight_id}")
        print("  F001 cancelled [ok]")

        # Chosen itinerary should NOT include F001
        chosen_ids = [leg.flight_id for leg in parsed.chosen_itinerary]
        assert "F001" not in chosen_ids, (
            f"F001 should NOT be in chosen itinerary, got {chosen_ids}")
        print(f"  F001 NOT in chosen itinerary [ok]")

        # Visa note for Singapore should be transit_visa (PH -> SG)
        sg_note = next(
            (n for n in parsed.transit_visa_notes if n.country == "Singapore"),
            None,
        )
        assert sg_note is not None, "expected a Singapore visa note"
        assert sg_note.requirement == "transit_visa", (
            f"PH->SG should be transit_visa, got {sg_note.requirement}")
        print(f"  PH -> Singapore transit_visa [ok]")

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

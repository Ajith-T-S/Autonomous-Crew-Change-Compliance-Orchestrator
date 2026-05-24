"""Travel specialist verification.

The hand-built result models the demo's Phase 4 flow exactly:
    1. Pool: F001 ($412), F002 ($498), F004 ($510) -- cheapest first.
    2. Travel picks F001. watch_status #1 -> on_time. #2 -> cancelled
       (injected for demo at watch threshold 2).
    3. Travel rebooks to F002. watch_status #1 -> on_time. #2 -> on_time.
       Confirmed.
    4. Visa check PH -> Singapore: transit_visa, 5-day lead.
    5. final_status='rebooked', one RebookingEvent.

Run:
    uv run python -m scripts.verify_travel
    uv run python -m scripts.verify_travel --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import date, datetime, timedelta, timezone

# Singapore / Manila are +08:00
_TZ_PLUS_8 = timezone(timedelta(hours=8))

from app.logging_config import configure_logging
from app.specialists.mcp_registry import MCP_SERVERS
from app.specialists.runner import MCPBridge, estimate_cost_usd, run_specialist
from app.specialists.schemas import (
    FlightLeg,
    RebookingEvent,
    TransitVisaNote,
    TravelBrief,
    TravelResult,
)
from app.specialists.travel import build_spec

configure_logging()


SAMPLE_RUN_ID = f"verify_travel_{uuid.uuid4().hex[:8]}"

SAMPLE_BRIEF = TravelBrief(
    run_id=SAMPLE_RUN_ID,
    candidate_id="M001",
    nationality="Philippines",
    origin_airport="MNL",
    target_airport="SIN",
    target_port="Singapore",
    target_port_country="Singapore",
    embark_date_window_start=date(2026, 6, 2),
    embark_date_window_end=date(2026, 6, 3),
)


def _hand_built_plausible_result() -> TravelResult:
    """Plausible result modeling the demo Phase 4 flow."""
    return TravelResult(
        run_id=SAMPLE_RUN_ID,
        candidate_id="M001",
        origin_airport="MNL",
        target_airport="SIN",
        target_port="Singapore",
        target_port_country="Singapore",
        embark_date_window_start=date(2026, 6, 2),
        embark_date_window_end=date(2026, 6, 3),
        chosen_itinerary=[
            FlightLeg(
                flight_id="F002",
                origin="MNL",
                dest="SIN",
                depart_at=datetime(2026, 6, 2, 15, 10, tzinfo=_TZ_PLUS_8),
                arrive_at=datetime(2026, 6, 2, 19, 25, tzinfo=_TZ_PLUS_8),
                carrier="SQ",
                price_usd="498.00",
            ),
        ],
        chosen_itinerary_total_usd="498.00",
        transit_visa_notes=[
            TransitVisaNote(
                country="Singapore",
                requirement="transit_visa",
                lead_time_days=5,
                detail="PH -> SG requires a seaman's transit visa; "
                       "5-7 working days lead per visa_rules.",
            ),
        ],
        rebooking_events=[
            RebookingEvent(
                cancelled_flight_id="F001",
                cancelled_at_watch_count=2,
                cancellation_reason="injected for demo (watch threshold reached)",
                replacement_flight_id="F002",
                decision_rationale="Next cheapest in pool by $86 ($498 vs $412); "
                                    "confirmed on_time across two polls.",
            ),
        ],
        final_status="rebooked",
        summary=(
            "Routed M001 MNL->SIN on 2026-06-02 via SQ F002 at $498. "
            "Initially picked PR F001 at $412 but watch_status surfaced a "
            "cancellation on the second poll; autonomously rebooked to F002. "
            "Visa: PH->SG transit visa required, 5-7 working days lead time."
        ),
    )


async def dry_run() -> int:
    spec = build_spec()
    print(f"=== specialist: {spec.name} ===")
    print(f"  model:           {spec.model}")
    print(f"  max_steps:       {spec.max_steps}")
    print(f"  max_budget_usd:  ${spec.max_budget_usd:.2f}")
    print(f"  mcp_servers:     {list(spec.mcp_servers)}")
    print(f"  allowed_tools:   {list(spec.allowed_tools)}")

    sp = spec.system_prompt
    assert sp.startswith("# Travel Coordination specialist"), (
        "prompt didn't load"
    )
    print(f"  system_prompt:   {len(sp)} chars loaded from "
          f"{spec.system_prompt_path.name}")
    print()

    bridge = MCPBridge()
    try:
        configs = [MCP_SERVERS[name] for name in spec.mcp_servers]
        await bridge.open(configs)
        all_tools_unfiltered = bridge.anthropic_tools()
        tools = bridge.anthropic_tools(allowed=spec.allowed_tools)
    finally:
        await bridge.close()

    print(f"=== bridge spawned {len(configs)} MCP servers; "
          f"saw {len(all_tools_unfiltered)} tools total, "
          f"allowlist exposes {len(tools)} ===")
    for t in tools:
        first_line = (t["description"] or "").splitlines()[0][:70]
        print(f"  {t['name']}: {first_line}...")
        props = list(t["input_schema"].get("properties", {}).keys())
        print(f"    inputs: {props}")

    # Travel must not see crew_db, cert_registry, port_rules, or notify.
    surfaced = {t["name"] for t in tools}
    assert surfaced == set(spec.allowed_tools), (
        f"surface mismatch: {surfaced} vs {spec.allowed_tools}"
    )
    for forbidden in ("lookup_mariner", "list_mariners", "check_mariner",
                      "get_port_brief", "send_message"):
        assert forbidden not in surfaced, (
            f"{forbidden!r} should NOT be in Travel's tool surface"
        )
    print()

    print("=== sample brief ===")
    print(SAMPLE_BRIEF.model_dump_json(indent=2))
    print()

    hand_built = _hand_built_plausible_result()
    parsed = TravelResult.model_validate_json(hand_built.model_dump_json())
    print("=== result schema accepts hand-built plausible answer ===")
    print(f"  chosen_itinerary: "
          f"{[leg.flight_id for leg in parsed.chosen_itinerary]}")
    print(f"  total_usd:        ${parsed.chosen_itinerary_total_usd}")
    print(f"  visa notes:       "
          f"{[(n.country, n.requirement) for n in parsed.transit_visa_notes]}")
    print(f"  rebooking_events: {len(parsed.rebooking_events)}")
    for ev in parsed.rebooking_events:
        print(f"    - {ev.cancelled_flight_id} cancelled at watch "
              f"#{ev.cancelled_at_watch_count} -> "
              f"replaced with {ev.replacement_flight_id}")
    print(f"  final_status:     {parsed.final_status}")
    assert parsed.final_status == "rebooked"
    assert len(parsed.rebooking_events) == 1
    assert parsed.rebooking_events[0].cancelled_flight_id == "F001"
    assert parsed.rebooking_events[0].replacement_flight_id == "F002"
    assert parsed.chosen_itinerary[0].flight_id == "F002"
    print(f"  summary: {parsed.summary[:80]}...")
    print()

    # Cost projection: Travel can do ~8 tool calls (4 searches +
    # 2 watches on each of 2 candidate flights + 1 visa check).
    notional_in = 10000
    notional_out = 1500
    projected = estimate_cost_usd(spec.model, notional_in, notional_out)
    print("=== notional cost projection ===")
    print(f"  model: {spec.model}")
    print(f"  notional {notional_in} input + {notional_out} output tokens")
    print(f"  estimated: ${projected:.4f}")
    print(f"  budget cap: ${spec.max_budget_usd:.2f}  "
          f"({'within' if projected < spec.max_budget_usd else 'OVER'} cap)")
    print()
    print("DRY-RUN PASSED -- specialist is ready to invoke live.")
    print("To run live: uv run python -m scripts.verify_travel --live")
    return 0


async def live() -> int:
    spec = build_spec()
    print(f"Running {spec.name} live against {spec.model}...")
    print(f"Budget cap: ${spec.max_budget_usd:.2f}, max_steps: {spec.max_steps}")
    print(f"Demo expectation: F001 picked first, cancels on 2nd watch, "
          f"rebooks to F002 (next cheapest).")
    print()
    result, stats = await run_specialist(spec, SAMPLE_BRIEF)
    print("=== result ===")
    print(json.dumps(result.model_dump(mode="json"), indent=2, default=str))
    print()
    print("=== stats ===")
    print(f"  steps: {stats.steps}")
    print(f"  input_tokens: {stats.input_tokens}")
    print(f"  output_tokens: {stats.output_tokens}")
    print(f"  spend_usd: ${stats.spend_usd:.4f}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true",
                   help="Run the specialist for real (costs tokens).")
    args = p.parse_args()
    return asyncio.run(live() if args.live else dry_run())


if __name__ == "__main__":
    raise SystemExit(main())

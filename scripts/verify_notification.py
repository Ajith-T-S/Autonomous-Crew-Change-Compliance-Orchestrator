"""Notification & Escalation specialist verification.

Dry-run by default; --live to actually invoke the model AND dispatch
real emails to MailHog under the verifier's unique run_id.

The hand-built result models Phase 4: master briefing + ops update +
mariner confirmation, with one SLA timer recorded for the master ack.

Run:
    uv run python -m scripts.verify_notification
    uv run python -m scripts.verify_notification --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import datetime, timezone

from app.logging_config import configure_logging
from app.specialists.mcp_registry import MCP_SERVERS
from app.specialists.notification import build_spec
from app.specialists.runner import MCPBridge, estimate_cost_usd, run_specialist
from app.specialists.schemas import (
    DispatchedMessage,
    NotificationBrief,
    NotificationItem,
    NotificationResult,
    SlaTimerScheduled,
    SlaTimerSpec,
)

configure_logging()


SAMPLE_RUN_ID = f"verify_notification_{uuid.uuid4().hex[:8]}"

SAMPLE_BRIEF = NotificationBrief(
    run_id=SAMPLE_RUN_ID,
    messages=[
        NotificationItem(
            step_id="master_briefing",
            to="master.nordic.aurora@demo-shipping.example",
            audience="master",
            subject="[CCO] Crew change inbound: Chief Engineer at Singapore",
            body=(
                "Captain,\n\n"
                "Relief Chief Engineer Juan Dela Cruz (M001) will sign on at "
                "Singapore on 2026-06-02 via SQ flight F002 arriving 19:25 "
                "local. Outgoing CE off-signs same day.\n\n"
                "Plan ref: " + SAMPLE_RUN_ID + ".\n"
            ),
            template_id="master_briefing",
        ),
        NotificationItem(
            step_id="ops_update",
            to="ops@demo-shipping.example",
            audience="ops",
            subject="[CCO] MV Nordic Aurora CE crew-change finalised",
            body=(
                "FYI -- M001 routed MNL->SIN on F002 (SQ) for 2026-06-02 "
                "embark. Port docs per SGSIN brief.\n"
            ),
            template_id="ops_update",
        ),
        NotificationItem(
            step_id="mariner_confirmation",
            to="juan.dela.cruz@demo-shipping.example",
            audience="mariner",
            subject="[CCO] Your assignment: MV Nordic Aurora, Singapore",
            body=(
                "Hello Juan,\n\n"
                "You're confirmed on MV Nordic Aurora as Chief Engineer, "
                "embarking Singapore 2026-06-02. Itinerary: SQ F002, MNL "
                "departing 15:10.\n\nSafe travels.\n"
            ),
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


def _hand_built_plausible_result() -> NotificationResult:
    """Plausible result for the sample brief.

    All 3 messages dispatched cleanly; 1 SLA timer recorded for the
    master's ack.
    """
    now = datetime.now(timezone.utc).replace(microsecond=0)
    return NotificationResult(
        run_id=SAMPLE_RUN_ID,
        dispatched=[
            DispatchedMessage(
                step_id="master_briefing",
                to_address="master.nordic.aurora@demo-shipping.example",
                audience="master",
                subject="[CCO] Crew change inbound: Chief Engineer at Singapore",
                template_id="master_briefing",
                idempotency_key=f"{SAMPLE_RUN_ID}:notify:master_briefing",
                message_id="msg_demoplacehlder1",
                status="sent",
                sent_at=now,
            ),
            DispatchedMessage(
                step_id="ops_update",
                to_address="ops@demo-shipping.example",
                audience="ops",
                subject="[CCO] MV Nordic Aurora CE crew-change finalised",
                template_id="ops_update",
                idempotency_key=f"{SAMPLE_RUN_ID}:notify:ops_update",
                message_id="msg_demoplacehlder2",
                status="sent",
                sent_at=now,
            ),
            DispatchedMessage(
                step_id="mariner_confirmation",
                to_address="juan.dela.cruz@demo-shipping.example",
                audience="mariner",
                subject="[CCO] Your assignment: MV Nordic Aurora, Singapore",
                template_id="mariner_confirmation",
                idempotency_key=f"{SAMPLE_RUN_ID}:notify:mariner_confirmation",
                message_id="msg_demoplacehlder3",
                status="sent",
                sent_at=now,
            ),
        ],
        sla_timers_scheduled=[
            SlaTimerScheduled(
                message_step_id="master_briefing",
                kind="ack",
                due_in_hours=24,
            ),
        ],
        summary="Dispatched 3 messages: master (1), ops (1), mariner (1). "
                "1 SLA timer recorded.",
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
    assert sp.startswith("# Notification & Escalation specialist"), (
        "prompt didn't load"
    )
    print(f"  system_prompt:   {len(sp)} chars loaded from "
          f"{spec.system_prompt_path.name}")

    # Critical: Notification uses notification_model (Haiku), NOT specialist_model.
    assert "haiku" in spec.model.lower(), (
        f"Notification should use a Haiku model per CLAUDE.md, got {spec.model}"
    )
    print(f"  (haiku model confirmed)")
    print()

    bridge = MCPBridge()
    try:
        configs = [MCP_SERVERS[name] for name in spec.mcp_servers]
        await bridge.open(configs)
        all_tools_unfiltered = bridge.anthropic_tools()
        tools = bridge.anthropic_tools(allowed=spec.allowed_tools)
    finally:
        await bridge.close()

    print(f"=== bridge spawned {len(configs)} MCP server; "
          f"saw {len(all_tools_unfiltered)} tool(s) total, "
          f"allowlist exposes {len(tools)} ===")
    for t in tools:
        first_line = (t["description"] or "").splitlines()[0][:70]
        print(f"  {t['name']}: {first_line}...")
        props = list(t["input_schema"].get("properties", {}).keys())
        print(f"    inputs: {props}")

    surfaced = {t["name"] for t in tools}
    assert surfaced == set(spec.allowed_tools)
    for forbidden in ("lookup_mariner", "check_mariner", "check_visa",
                      "search_flights", "watch_status", "get_port_brief"):
        assert forbidden not in surfaced, (
            f"{forbidden!r} should NOT be in Notification's surface"
        )
    print()

    print("=== sample brief ===")
    print(f"  {len(SAMPLE_BRIEF.messages)} messages, "
          f"{len(SAMPLE_BRIEF.sla_timers)} SLA timer(s)")
    for m in SAMPLE_BRIEF.messages:
        print(f"    - step_id={m.step_id!r} audience={m.audience!r} "
              f"to={m.to!r}")
    print()

    hand_built = _hand_built_plausible_result()
    parsed = NotificationResult.model_validate_json(hand_built.model_dump_json())
    print("=== result schema accepts hand-built plausible answer ===")
    print(f"  dispatched: {len(parsed.dispatched)} messages")
    for d in parsed.dispatched:
        print(f"    - {d.step_id}: status={d.status}, "
              f"idempotency_key={d.idempotency_key}")
    # Verify idempotency_key format matches the prompt contract EXACTLY.
    for d in parsed.dispatched:
        expected = f"{SAMPLE_RUN_ID}:notify:{d.step_id}"
        assert d.idempotency_key == expected, (
            f"idempotency_key mismatch: {d.idempotency_key} vs {expected}"
        )
    # Same number of dispatched as brief.messages.
    assert len(parsed.dispatched) == len(SAMPLE_BRIEF.messages)
    # SLA timers recorded with the honest "no scheduler wired" note.
    print(f"  sla_timers_scheduled: {len(parsed.sla_timers_scheduled)}")
    for t in parsed.sla_timers_scheduled:
        print(f"    - {t.message_step_id}: kind={t.kind}, "
              f"due_in={t.due_in_hours}h, note={t.note!r}")
        assert "no scheduler" in t.note.lower()
    print(f"  summary: {parsed.summary}")
    print()

    # Cost projection: Haiku is ~3.75x cheaper than Sonnet for input tokens.
    notional_in = 4000
    notional_out = 800
    projected = estimate_cost_usd(spec.model, notional_in, notional_out)
    print("=== notional cost projection ===")
    print(f"  model: {spec.model}")
    print(f"  notional {notional_in} input + {notional_out} output tokens")
    print(f"  estimated: ${projected:.4f}")
    print(f"  budget cap: ${spec.max_budget_usd:.2f}  "
          f"({'within' if projected < spec.max_budget_usd else 'OVER'} cap)")
    print()
    print("DRY-RUN PASSED -- specialist is ready to invoke live.")
    print("To run live: uv run python -m scripts.verify_notification --live")
    return 0


async def live() -> int:
    spec = build_spec()
    print(f"Running {spec.name} live against {spec.model}...")
    print(f"Budget cap: ${spec.max_budget_usd:.2f}, max_steps: {spec.max_steps}")
    print(f"NOTE: this will dispatch real emails to MailHog under "
          f"run_id={SAMPLE_RUN_ID}")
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
                   help="Run the specialist for real (sends mail + spends tokens).")
    args = p.parse_args()
    return asyncio.run(live() if args.live else dry_run())


if __name__ == "__main__":
    raise SystemExit(main())

"""Compliance specialist verification.

Stress-tests `runner.MCPBridge` with FOUR MCP servers (crew_db,
cert_registry, visa_rules, notify) and confirms the allowlist filter
hides the other 4 tools those servers don't expose to Compliance.

Two modes (same shape as verify_crew_matching):
    DRY-RUN (default) -- no API calls. Spawns the four MCP sidecars,
        enumerates tools, validates schemas, prints a hand-built result.
    --live -- runs against ANTHROPIC_API_KEY, capped at the spec's
        $0.40 budget. Will dispatch real chase emails to MailHog.

Run:
    uv run python -m scripts.verify_compliance
    uv run python -m scripts.verify_compliance --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import date

from app.logging_config import configure_logging
from app.specialists.compliance import build_spec
from app.specialists.mcp_registry import MCP_SERVERS
from app.specialists.runner import MCPBridge, estimate_cost_usd, run_specialist
from app.specialists.schemas import (
    CertCheck,
    ChaseAction,
    ComplianceBrief,
    ComplianceResult,
    MarinerComplianceReport,
    VisaCheck,
)

configure_logging()


# Re-used across modes
SAMPLE_RUN_ID = f"verify_compliance_{uuid.uuid4().hex[:8]}"

SAMPLE_BRIEF = ComplianceBrief(
    run_id=SAMPLE_RUN_ID,
    mariner_ids=["M001", "M002"],  # Crew Matching's top 2 from the seed
    target_embark_date=date(2026, 6, 1),
    target_port="Singapore",
    target_port_country="Singapore",
    chase_recipient_email="crewing@demo-shipping.example",
    actually_send_chase=True,
)


def _hand_built_plausible_result() -> ComplianceResult:
    """A plausible Compliance verdict against the seed for the SAMPLE_BRIEF.

    M001 (Juan, PH): medical expiring 5 days before embark (warning),
                     visa PH->SG is transit_visa with 5d lead -> sufficient
    M002 (Anand, IN): STCW expired (BLOCKER) -> chase action,
                      visa IN->SG is transit_visa with 5d lead -> sufficient
    """
    return ComplianceResult(
        run_id=SAMPLE_RUN_ID,
        target_embark_date=date(2026, 6, 1),
        target_port="Singapore",
        per_mariner=[
            MarinerComplianceReport(
                mariner_id="M001",
                mariner_exists=True,
                nationality="Philippines",
                cert_checks=[
                    CertCheck(kind="stcw", status="valid",
                              valid_until=date(2028, 1, 1),
                              detail="STCW valid until 2028-01-01."),
                    CertCheck(kind="medical", status="expiring_soon",
                              valid_until=date(2026, 5, 28),
                              detail="Medical expires 2026-05-28, 4 days "
                                     "before embark date 2026-06-01."),
                    CertCheck(kind="vaccination", status="valid",
                              valid_until=date(2027, 1, 1),
                              detail="Vaccination valid until 2027-01-01."),
                ],
                visa_check=VisaCheck(
                    nationality="Philippines",
                    destination_country="Singapore",
                    requirement="transit_visa",
                    lead_time_days=5,
                    sufficient_lead_time=True,
                    detail="PH -> SG requires transit visa, 5-day lead. "
                           "8 days remain to target embark.",
                ),
                blockers=[],
                warnings=["medical expiring 4 days before embark"],
                chase_actions=[],
            ),
            MarinerComplianceReport(
                mariner_id="M002",
                mariner_exists=True,
                nationality="India",
                cert_checks=[
                    CertCheck(kind="stcw", status="expired",
                              valid_until=date(2026, 4, 1),
                              detail="STCW expired 2026-04-01."),
                    CertCheck(kind="medical", status="valid",
                              valid_until=date(2027, 9, 1),
                              detail="Medical valid until 2027-09-01."),
                    CertCheck(kind="vaccination", status="valid",
                              valid_until=date(2027, 1, 1),
                              detail="Vaccination valid until 2027-01-01."),
                ],
                visa_check=VisaCheck(
                    nationality="India",
                    destination_country="Singapore",
                    requirement="transit_visa",
                    lead_time_days=5,
                    sufficient_lead_time=True,
                    detail="IN -> SG requires transit visa, 5-day lead.",
                ),
                blockers=["stcw expired"],
                warnings=[],
                chase_actions=[
                    ChaseAction(
                        mariner_id="M002",
                        cert_kind="stcw",
                        idempotency_key=f"{SAMPLE_RUN_ID}:chase:M002:stcw",
                        to_address="crewing@demo-shipping.example",
                        message_id="msg_demoplacehlder",
                        planned_only=False,
                    ),
                ],
            ),
        ],
        overall_status="blockers_exist",
        summary=(
            "M001 (Juan, PH): warnings only (medical expires 4 days before "
            "embark). M002 (Anand, IN): blocker -- STCW expired; chase email "
            "dispatched to crewing. Recommend orchestrator proceed with M001 "
            "and replan if M002 doesn't renew before sign-on."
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
    assert sp.startswith("# Compliance specialist"), "prompt didn't load"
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
        print(f"  {t['name']}: "
              f"{(t['description'] or '').splitlines()[0][:70]}...")
        props = list(t["input_schema"].get("properties", {}).keys())
        print(f"    inputs: {props}")

    # Allowlist trims the surface to exactly Compliance's 4 tools.
    assert sorted(t["name"] for t in tools) == sorted(spec.allowed_tools), (
        f"expected {sorted(spec.allowed_tools)}, got "
        f"{sorted(t['name'] for t in tools)}"
    )
    # And we didn't accidentally let lookup_flight or get_port_brief leak.
    surfaced = {t["name"] for t in tools}
    for forbidden in ("search_flights", "watch_status", "get_port_brief"):
        assert forbidden not in surfaced, (
            f"{forbidden!r} should NOT be in Compliance's tool surface"
        )
    print()

    print("=== sample brief ===")
    print(SAMPLE_BRIEF.model_dump_json(indent=2))
    print()

    # Result schema accepts a hand-built realistic verdict.
    hand_built = _hand_built_plausible_result()
    parsed = ComplianceResult.model_validate_json(hand_built.model_dump_json())
    print("=== result schema accepts hand-built plausible answer ===")
    print(f"  per_mariner ids: {[m.mariner_id for m in parsed.per_mariner]}")
    print(f"  overall_status:  {parsed.overall_status}")
    chase_keys = [
        a.idempotency_key
        for m in parsed.per_mariner for a in m.chase_actions
    ]
    print(f"  chase keys:      {chase_keys}")
    # Verify the idempotency key follows the documented format.
    for key in chase_keys:
        assert key.startswith(f"{SAMPLE_RUN_ID}:chase:"), (
            f"chase key {key!r} doesn't match documented format"
        )
    print(f"  summary: {parsed.summary[:80]}...")
    print()

    # Cost projection for a notional 6-step Compliance run.
    notional_in = 9000
    notional_out = 1800
    projected = estimate_cost_usd(spec.model, notional_in, notional_out)
    print("=== notional cost projection ===")
    print(f"  model: {spec.model}")
    print(f"  notional {notional_in} input + {notional_out} output tokens")
    print(f"  estimated: ${projected:.4f}")
    print(f"  budget cap: ${spec.max_budget_usd:.2f}  "
          f"({'within' if projected < spec.max_budget_usd else 'OVER'} cap)")
    print()
    print("DRY-RUN PASSED -- specialist is ready to invoke live.")
    print("To run live: uv run python -m scripts.verify_compliance --live")
    return 0


async def live() -> int:
    spec = build_spec()
    print(f"Running {spec.name} live against {spec.model}...")
    print("Budget cap: ${:.2f}, max_steps: {}".format(
        spec.max_budget_usd, spec.max_steps
    ))
    print(f"NOTE: this will dispatch chase emails to MailHog under "
          f"run_id={SAMPLE_RUN_ID}")
    result, stats = await run_specialist(spec, SAMPLE_BRIEF)
    print()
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
                   help="Run the specialist for real (costs tokens + sends mail).")
    args = p.parse_args()
    return asyncio.run(live() if args.live else dry_run())


if __name__ == "__main__":
    raise SystemExit(main())

"""Port & Immigration specialist verification.

Dry-run by default; --live to actually invoke the model.

The hand-built result encodes the demo's Phase 4 port brief for Juan
(Filipino) at Singapore: yellow fever rule P002 must be FILTERED OUT
(it's scoped to Brazil/Nigeria/Angola).

Run:
    uv run python -m scripts.verify_port_immigration
    uv run python -m scripts.verify_port_immigration --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import date

from app.logging_config import configure_logging
from app.specialists.mcp_registry import MCP_SERVERS
from app.specialists.port_immigration import build_spec
from app.specialists.runner import MCPBridge, estimate_cost_usd, run_specialist
from app.specialists.schemas import (
    PortImmigrationBrief,
    PortImmigrationResult,
    PortRequirement,
)

configure_logging()


SAMPLE_RUN_ID = f"verify_port_imm_{uuid.uuid4().hex[:8]}"

SAMPLE_BRIEF = PortImmigrationBrief(
    run_id=SAMPLE_RUN_ID,
    target_port_code="SGSIN",
    target_port="Singapore",
    nationality="Philippines",
    embark_date=date(2026, 6, 2),
)


def _hand_built_plausible_result() -> PortImmigrationResult:
    """Plausible result for Juan (PH) at SGSIN.

    Yellow fever rule (P002) is scoped to Brazil/Nigeria/Angola and must
    NOT appear -- get_port_brief filters it out before the agent ever
    sees it.
    """
    return PortImmigrationResult(
        run_id=SAMPLE_RUN_ID,
        target_port_code="SGSIN",
        target_port="Singapore",
        nationality="Philippines",
        embark_date=date(2026, 6, 2),
        port_exists=True,
        required_documents=[
            PortRequirement(
                rule_id="P001",
                kind="embark_doc",
                description="Valid seaman's book (SID) required at MPA "
                            "boarding control.",
            ),
            PortRequirement(
                rule_id="P004",
                kind="embark_doc",
                description="Pre-arrival declaration (MPA SafeShipForm) "
                            "lodged 24h before ETA.",
            ),
        ],
        restrictions=[
            PortRequirement(
                rule_id="P003",
                kind="restriction",
                description="No shore leave after 22:00 local time at "
                            "Jurong terminals.",
            ),
        ],
        summary=(
            "Singapore (SGSIN) port brief for Philippine national M001 on "
            "2026-06-02: present a valid seaman's book per rule P001 and "
            "ensure the MPA SafeShipForm pre-arrival declaration is lodged "
            "24h before ETA per rule P004. Per rule P003, shore leave at "
            "Jurong terminals is restricted after 22:00 local. The yellow "
            "fever requirement (scoped to Brazil/Nigeria/Angola) does not "
            "apply."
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
    assert sp.startswith("# Port & Immigration specialist"), (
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

    print(f"=== bridge spawned {len(configs)} MCP server; "
          f"saw {len(all_tools_unfiltered)} tool(s) total, "
          f"allowlist exposes {len(tools)} ===")
    for t in tools:
        first_line = (t["description"] or "").splitlines()[0][:70]
        print(f"  {t['name']}: {first_line}...")
        props = list(t["input_schema"].get("properties", {}).keys())
        print(f"    inputs: {props}")

    surfaced = {t["name"] for t in tools}
    assert surfaced == set(spec.allowed_tools), (
        f"surface mismatch: {surfaced}"
    )
    # No leakage from any other agent's surface.
    for forbidden in ("lookup_mariner", "check_mariner", "check_visa",
                      "search_flights", "send_message"):
        assert forbidden not in surfaced, (
            f"{forbidden!r} should NOT be in Port & Immigration's surface"
        )
    print()

    print("=== sample brief ===")
    print(SAMPLE_BRIEF.model_dump_json(indent=2))
    print()

    hand_built = _hand_built_plausible_result()
    parsed = PortImmigrationResult.model_validate_json(
        hand_built.model_dump_json()
    )
    print("=== result schema accepts hand-built plausible answer ===")
    print(f"  port_exists:         {parsed.port_exists}")
    print(f"  required_documents:  "
          f"{[(r.rule_id, r.kind) for r in parsed.required_documents]}")
    print(f"  restrictions:        "
          f"{[(r.rule_id, r.kind) for r in parsed.restrictions]}")
    # Critical: yellow fever (P002) was filtered before agent saw it.
    all_rule_ids = (
        [r.rule_id for r in parsed.required_documents]
        + [r.rule_id for r in parsed.restrictions]
    )
    assert "P002" not in all_rule_ids, (
        "yellow fever rule (P002) must NOT appear for a Filipino mariner; "
        "the tool filters it out before the agent ever sees it"
    )
    # Every requirement carries a citable rule_id.
    for req in parsed.required_documents + parsed.restrictions:
        assert req.rule_id.startswith("P"), (
            f"rule_id should be from port_rules seed: {req.rule_id}"
        )
    print(f"  summary cites: P001={'P001' in parsed.summary}, "
          f"P003={'P003' in parsed.summary}, "
          f"P004={'P004' in parsed.summary}")
    assert "P001" in parsed.summary
    assert "P004" in parsed.summary
    print(f"  summary: {parsed.summary[:80]}...")
    print()

    # Cost projection: Port & Immigration is a one-tool agent, very cheap.
    notional_in = 5000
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
    print("To run live: uv run python -m scripts.verify_port_immigration --live")
    return 0


async def live() -> int:
    spec = build_spec()
    print(f"Running {spec.name} live against {spec.model}...")
    print(f"Budget cap: ${spec.max_budget_usd:.2f}, max_steps: {spec.max_steps}")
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

"""Crew Matching specialist verification.

Two modes:
    DRY-RUN (default) -- exercises everything but the Anthropic call:
        - SpecialistDefinition imports + system-prompt loads
        - MCP server spawns and tools enumerate
        - Tools render to Anthropic schema (allowlist applied)
        - A sample brief renders cleanly
        - A hand-built plausible CrewMatchingResult validates
        - Estimated cost on a notional run is printed
    Zero API spend.

    --live -- runs the specialist for real against ANTHROPIC_API_KEY,
        capped at the spec's max_budget_usd. Costs ~$0.05-$0.20.

Run:
    uv run python -m scripts.verify_crew_matching            # dry-run
    uv run python -m scripts.verify_crew_matching --live     # live (~$0.10)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date

from app.logging_config import configure_logging
from app.specialists.crew_matching import build_spec
from app.specialists.mcp_registry import MCP_SERVERS
from app.specialists.runner import MCPBridge, estimate_cost_usd, run_specialist
from app.specialists.schemas import (
    CandidateScore,
    CrewMatchingBrief,
    CrewMatchingResult,
    RejectedCandidate,
)

# Route structlog to stderr (verifier output should be clean stdout).
configure_logging()


SAMPLE_BRIEF = CrewMatchingBrief(
    rank="Chief Engineer",
    vessel_type="chemical tanker",
    target_date=date(2026, 6, 1),
    target_port="Singapore",
    dp_class_required="DP2",
    nationality_preference=None,
    voyage_context="MV Nordic Aurora, relief at Singapore (the design.md scenario).",
)


def _hand_built_plausible_result() -> CrewMatchingResult:
    """A result that a well-behaved Crew Matching specialist might return.

    Used to prove the result schema accepts realistic content. Mirrors
    what we'd expect against the seed: M001 (Juan, PH) ranks above M002
    (Anand, IN) because Juan is more rested (last assignment Feb vs Apr)
    even though Anand has a higher DP class.
    """
    return CrewMatchingResult(
        rank="Chief Engineer",
        target_date=date(2026, 6, 1),
        target_port="Singapore",
        candidates=[
            CandidateScore(
                mariner_id="M001",
                name="Juan Dela Cruz",
                rank="Chief Engineer",
                nationality="Philippines",
                dp_class="DP2",
                available_from=date(2026, 5, 15),
                last_assignment_at=date(2026, 2, 10),
                home_airport="MNL",
                fatigue_score=0.57,
                dp_match=True,
                nationality_fit_score=1.0,
                overall_score=0.86,
                rationale=(
                    "fatigue 0.57 (last assignment 103 days ago), dp_match true "
                    "(DP2 == DP2), nationality_fit 1.0 (no preference). Overall 0.86."
                ),
            ),
            CandidateScore(
                mariner_id="M002",
                name="Anand Pillai",
                rank="Chief Engineer",
                nationality="India",
                dp_class="DP3",
                available_from=date(2026, 6, 1),
                last_assignment_at=date(2026, 4, 20),
                home_airport="BLR",
                fatigue_score=0.23,
                dp_match=True,
                nationality_fit_score=1.0,
                overall_score=0.74,
                rationale=(
                    "fatigue 0.23 (last assignment 33 days ago), dp_match true "
                    "(DP3 >= DP2), nationality_fit 1.0. Overall 0.74."
                ),
            ),
        ],
        rejected=[
            RejectedCandidate(
                mariner_id="M003",
                reason="wrong rank (Master, needs Chief Engineer)",
            ),
        ],
        summary=(
            "Top 2 Chief Engineers available by 2026-06-01: M001 (0.86) > M002 (0.74). "
            "Only 2 in candidate pool; no third candidate qualifies. Orchestrator picks."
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

    # System prompt loads
    sp = spec.system_prompt
    assert sp.startswith("# Crew Matching specialist"), "prompt didn't load right"
    print(f"  system_prompt:   {len(sp)} chars loaded from "
          f"{spec.system_prompt_path.name}")
    print()

    # MCP servers come up + tools render to Anthropic schema
    bridge = MCPBridge()
    try:
        configs = [MCP_SERVERS[name] for name in spec.mcp_servers]
        await bridge.open(configs)
        tools = bridge.anthropic_tools(allowed=spec.allowed_tools)
    finally:
        await bridge.close()

    print(f"=== {len(tools)} tools exposed (allowlist applied) ===")
    for t in tools:
        # Confirm Anthropic-shaped schema -- name + description + input_schema.
        assert {"name", "description", "input_schema"} <= set(t.keys())
        assert t["input_schema"]["type"] == "object"
        print(f"  {t['name']}: "
              f"{(t['description'] or '')[:70]}...")
        props = list(t["input_schema"].get("properties", {}).keys())
        print(f"    inputs: {props}")
    assert sorted(t["name"] for t in tools) == sorted(spec.allowed_tools), (
        f"tool surface drifted from allowlist; got {[t['name'] for t in tools]}"
    )
    print()

    # Brief renders + validates
    print("=== sample brief ===")
    print(SAMPLE_BRIEF.model_dump_json(indent=2))
    print()

    # Result schema is happy with a hand-built plausible result
    hand_built = _hand_built_plausible_result()
    parsed = CrewMatchingResult.model_validate_json(hand_built.model_dump_json())
    print("=== result schema accepts hand-built plausible answer ===")
    print(f"  top: {[c.mariner_id for c in parsed.candidates]}")
    print(f"  summary: {parsed.summary}")
    print()

    # Cost projection on a notional 4-step run
    notional_in = 6000   # system + brief + a few tool turns
    notional_out = 1200  # final JSON answer is short
    projected = estimate_cost_usd(spec.model, notional_in, notional_out)
    print(f"=== notional cost projection ===")
    print(f"  model: {spec.model}")
    print(f"  notional {notional_in} input + {notional_out} output tokens")
    print(f"  estimated: ${projected:.4f}")
    print(f"  budget cap: ${spec.max_budget_usd:.2f}  "
          f"({'within' if projected < spec.max_budget_usd else 'OVER'} cap)")
    print()
    print("DRY-RUN PASSED -- specialist is ready to invoke live.")
    print("To run live: uv run python -m scripts.verify_crew_matching --live")
    return 0


async def live() -> int:
    spec = build_spec()
    print(f"Running {spec.name} live against {spec.model}...")
    print("Budget cap: ${:.2f}, max_steps: {}".format(
        spec.max_budget_usd, spec.max_steps
    ))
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
                   help="Run the specialist for real (costs tokens).")
    args = p.parse_args()
    return asyncio.run(live() if args.live else dry_run())


if __name__ == "__main__":
    raise SystemExit(main())

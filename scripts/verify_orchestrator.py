"""Master Orchestrator verification.

Dry-run by default (no API calls, no DB writes outside the trigger
test which uses a unique run_id).

Exercises:
    1. OrchestratorDefinition builds; system prompt loads; Opus model.
    2. Three host tools registered: spawn_subagent, write_audit, publish_plan.
    3. Each tool schema is a valid JSONSchema-shaped dict.
    4. spawn_subagent's enum lists exactly the five specialists.
    5. PlanArtifact validates a hand-built plausible plan.
    6. TriggerRequest validates the sample demo trigger.
    7. POST /trigger is mounted; rejects malformed body; accepts good body
       (writing a real `runs` row -- the background task is launched but
       its API call will be short-circuited by us removing the API key
       just for this slice). Actually simpler: just test the route shape
       via FastAPI's OpenAPI, not a live call. Live POST is for --live.
    8. GET /runs/{id} is mounted.

Run:
    uv run python -m scripts.verify_orchestrator
    uv run python -m scripts.verify_orchestrator --live  # full live run
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import date, datetime, timezone

from app.api.main import app as fastapi_app
from app.logging_config import configure_logging
from app.orchestrator.definition import build_spec as build_orchestrator
from app.orchestrator.host_tools import (
    HOST_TOOL_HANDLERS,
    HOST_TOOL_SCHEMAS,
)
from app.orchestrator.runner import run_orchestrator
from app.orchestrator.schemas import (
    CandidatePick,
    EmbarkInfo,
    OrchestratorBrief,
    OrchestratorResult,
    PlanArtifact,
    TriggerRequest,
    VesselInfo,
)
from app.specialists.runner import estimate_cost_usd

configure_logging()


SAMPLE_RUN_ID = f"verify_orch_{uuid.uuid4().hex[:8]}"

SAMPLE_TRIGGER = TriggerRequest(
    type="emergency",
    vessel=VesselInfo(
        id="V001",
        name="MV Nordic Aurora",
        type="Chemical Tanker",
        flag="BS",
    ),
    rank="Chief Engineer",
    embark=EmbarkInfo(
        port="Singapore",
        port_code="SGSIN",
        country="Singapore",
        date=date(2026, 6, 2),
    ),
    required_dp_class="DP2",
    requested_by="verifier",
    notes="Dry-run verification scenario.",
)

SAMPLE_BRIEF = OrchestratorBrief(
    run_id=SAMPLE_RUN_ID,
    trigger=SAMPLE_TRIGGER,
)


def _hand_built_plausible_plan() -> PlanArtifact:
    """A plausible PlanArtifact for the demo's happy path.

    Stand-in dicts for the specialist results -- in a live run these
    would be the actual model_dump() of CrewMatchingResult etc.
    """
    return PlanArtifact(
        run_id=SAMPLE_RUN_ID,
        trigger=SAMPLE_TRIGGER,
        candidate=CandidatePick(
            mariner_id="M001",
            name="Juan Dela Cruz",
            nationality="Philippines",
            rank_score=0.88,
            rationale="Top of Crew Matching's shortlist by fatigue + DP fit.",
        ),
        compliance={
            "run_id": SAMPLE_RUN_ID,
            "overall_status": "warnings_only",
            "per_mariner": [{"mariner_id": "M001",
                             "blockers": [],
                             "warnings": ["medical expiring in 5 days"]}],
            "summary": "M001 warnings only; medical expires 2026-05-28.",
        },
        itinerary={
            "run_id": SAMPLE_RUN_ID,
            "final_status": "rebooked",
            "chosen_itinerary": [{"flight_id": "F002", "price_usd": "498.00"}],
            "rebooking_events": [{"cancelled_flight_id": "F001",
                                   "cancelled_at_watch_count": 2}],
            "summary": "F001 cancelled on 2nd poll; rebooked to F002.",
        },
        port_docs={
            "run_id": SAMPLE_RUN_ID,
            "port_exists": True,
            "required_documents": [{"rule_id": "P001",
                                     "description": "Seaman's book"}],
            "summary": "Singapore (SGSIN) brief for PH national.",
        },
        notifications={
            "run_id": SAMPLE_RUN_ID,
            "dispatched": [{"step_id": "master_briefing", "status": "sent"}],
            "summary": "Dispatched 1 message: master (1).",
        },
        cost_usd=1.20,
        wall_clock_sec=240,
        assembled_at=datetime.now(timezone.utc),
    )


async def dry_run() -> int:
    print("=== orchestrator definition ===")
    spec = build_orchestrator()
    print(f"  name:            {spec.name}")
    print(f"  model:           {spec.model}")
    print(f"  max_steps:       {spec.max_steps}")
    print(f"  max_budget_usd:  ${spec.max_budget_usd:.2f}")

    sp = spec.system_prompt
    assert sp.startswith("# Master Orchestrator"), "prompt didn't load"
    print(f"  system_prompt:   {len(sp)} chars loaded from "
          f"{spec.system_prompt_path.name}")
    assert "opus" in spec.model.lower(), (
        f"Master Orchestrator should use an Opus model per CLAUDE.md, "
        f"got {spec.model}"
    )
    print(f"  (opus model confirmed)")
    print()

    print("=== host tools ===")
    tool_names = sorted(t["name"] for t in HOST_TOOL_SCHEMAS)
    print(f"  schemas registered: {tool_names}")
    handler_names = sorted(HOST_TOOL_HANDLERS.keys())
    print(f"  handlers wired:     {handler_names}")
    assert tool_names == handler_names, (
        "schema and handler tables out of sync"
    )
    assert tool_names == [
        "publish_plan", "read_memory", "spawn_subagent",
        "write_audit", "write_memory",
    ], f"unexpected host tool list: {tool_names}"

    # Every tool has the Anthropic-required keys.
    for t in HOST_TOOL_SCHEMAS:
        for required_key in ("name", "description", "input_schema"):
            assert required_key in t, f"{t['name']} missing {required_key!r}"
        assert isinstance(t["description"], str) and len(t["description"]) > 20

    # spawn_subagent's specialist enum lists exactly five names.
    sp_schema = next(t for t in HOST_TOOL_SCHEMAS if t["name"] == "spawn_subagent")
    enum = sp_schema["input_schema"]["properties"]["specialist"]["enum"]
    assert sorted(enum) == [
        "compliance", "crew_matching", "notification",
        "port_immigration", "travel",
    ], f"spawn_subagent enum drifted: {enum}"
    print(f"  spawn_subagent enum: {sorted(enum)}")
    print()

    print("=== sample trigger ===")
    print(SAMPLE_TRIGGER.model_dump_json(indent=2))
    print()

    print("=== PlanArtifact schema accepts hand-built plausible plan ===")
    plan = _hand_built_plausible_plan()
    # Round-trip via JSON to make sure pydantic accepts the wire shape.
    parsed = PlanArtifact.model_validate_json(plan.model_dump_json())
    print(f"  candidate:           {parsed.candidate.mariner_id} "
          f"({parsed.candidate.name})")
    print(f"  compliance status:   "
          f"{parsed.compliance['overall_status']!r}")
    print(f"  itinerary status:    "
          f"{parsed.itinerary['final_status']!r} "
          f"({len(parsed.itinerary['rebooking_events'])} rebooks)")
    print(f"  port_docs rules:     "
          f"{len(parsed.port_docs['required_documents'])} required")
    print(f"  notifications sent:  "
          f"{len(parsed.notifications['dispatched'])}")
    print(f"  cost_usd:            ${parsed.cost_usd:.2f}")
    print()

    # Hand-built OrchestratorResult validates.
    result = OrchestratorResult(
        run_id=SAMPLE_RUN_ID,
        status="pending_approval",
        summary="Picked M001; compliance warnings_only; travel rebooked "
                "F001 -> F002; SGSIN port brief; master briefing sent.",
        plan_artifact_persisted=True,
    )
    OrchestratorResult.model_validate_json(result.model_dump_json())
    print(f"=== OrchestratorResult schema accepts thin envelope: "
          f"status={result.status} ===")
    print()

    print("=== FastAPI routes mounted ===")
    paths = sorted(
        getattr(r, "path", "") for r in fastapi_app.routes
        if getattr(r, "path", "").startswith("/")
    )
    print(f"  paths: {paths}")
    assert "/trigger" in paths, "POST /trigger not mounted"
    assert "/runs/{run_id}" in paths, "GET /runs/{run_id} not mounted"
    assert "/health" in paths, "/health regressed"
    print()

    # Cost projection: orchestrator is Opus, expensive. 15 steps, ~12k input,
    # ~3k output (the specialist results in tool_results are big).
    notional_in = 14000
    notional_out = 3000
    projected = estimate_cost_usd(spec.model, notional_in, notional_out)
    print("=== notional cost projection (orchestrator ONLY) ===")
    print(f"  model: {spec.model}")
    print(f"  notional {notional_in} input + {notional_out} output tokens")
    print(f"  estimated: ${projected:.4f}")
    print(f"  budget cap: ${spec.max_budget_usd:.2f}  "
          f"({'within' if projected < spec.max_budget_usd else 'OVER'} cap)")
    print(f"  full-run total (orch + 5 specialists): ~${projected + 0.20:.2f}")
    print()

    print("DRY-RUN PASSED -- orchestrator is ready to invoke live.")
    print("To run live (will burn $1-$2 in API costs + send mail):")
    print("    uv run python -m scripts.verify_orchestrator --live")
    return 0


async def live() -> int:
    spec = build_orchestrator()
    print(f"Running orchestrator live against {spec.model}...")
    print(f"Budget cap: ${spec.max_budget_usd:.2f}, max_steps: {spec.max_steps}")
    print(f"This will spawn five specialists in sequence and dispatch "
          f"real chase/briefing emails to MailHog under run_id={SAMPLE_RUN_ID}.")
    print()

    # The trigger endpoint normally writes the runs row; for the live
    # verifier we bypass HTTP and write it ourselves so the orchestrator
    # has a runs row to update via publish_plan.
    from sqlalchemy import text  # noqa: PLC0415 -- localised
    from app.db import session_scope  # noqa: PLC0415

    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO runs (id, trigger_type, trigger_payload, status)
                    VALUES (:id, :ttype, CAST(:payload AS json), 'running')
                    """
                ),
                {
                    "id": SAMPLE_RUN_ID,
                    "ttype": SAMPLE_TRIGGER.type,
                    "payload": json.dumps(
                        SAMPLE_TRIGGER.model_dump(mode="json")
                    ),
                },
            )

    result, stats = await run_orchestrator(spec, SAMPLE_BRIEF)
    print("=== orchestrator result ===")
    print(json.dumps(result.model_dump(mode="json"), indent=2, default=str))
    print()
    print("=== stats ===")
    print(f"  steps: {stats.steps}")
    print(f"  input_tokens: {stats.input_tokens}")
    print(f"  output_tokens: {stats.output_tokens}")
    print(f"  spend_usd (orchestrator only): ${stats.spend_usd:.4f}")
    print()
    print("Inspect:")
    print(f"  curl http://127.0.0.1:8000/runs/{SAMPLE_RUN_ID}")
    print(f"  open http://localhost:8025  # MailHog inbox")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--live", action="store_true",
                   help="Spawn the orchestrator for real ($$ + sends mail).")
    args = p.parse_args()
    return asyncio.run(live() if args.live else dry_run())


if __name__ == "__main__":
    raise SystemExit(main())

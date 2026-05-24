"""Host tools exposed to the Master Orchestrator.

These are not MCP tools -- they are Python functions called in-process.
The Anthropic API doesn't distinguish; tools are just JSON schemas. The
orchestrator's runner intercepts tool_use blocks and dispatches them to
the handlers here.

Three tools in this iteration (read/write_memory deferred to a memory
milestone):

    spawn_subagent  -- invoke one of the five specialists
    write_audit     -- append to audit_log (idempotent)
    publish_plan    -- persist the final PlanArtifact to runs.plan

All side-effecting tools (write_audit, publish_plan) take a caller-
supplied idempotency_key just like notify.send_message does. Retries
dedupe by design.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger
from app.mail import send_email
from app.orchestrator.schemas import PlanArtifact
from app.settings import get_settings


def _memory_dir() -> Path:
    """Project memory dir. Overridable via CCO_MEMORY_DIR for tests."""
    override = os.environ.get("CCO_MEMORY_DIR")
    if override:
        return Path(override)
    # host_tools.py lives at app/orchestrator/host_tools.py; project root
    # is three parents up. The memory dir is project_root/memory.
    return Path(__file__).resolve().parents[2] / "memory"
from app.specialists.compliance import build_spec as build_compliance
from app.specialists.crew_matching import build_spec as build_crew_matching
from app.specialists.definition import SpecialistDefinition
from app.specialists.notification import build_spec as build_notification
from app.specialists.port_immigration import build_spec as build_port_immigration
from app.specialists.runner import (
    BudgetExceededError,
    ResultSchemaError,
    SpecialistError,
    run_specialist,
)
from app.specialists.travel import build_spec as build_travel

log = get_logger("orchestrator.host_tools")


# Specialist registry -- name -> (build_spec_fn, brief_class)
_SPECIALISTS: dict[str, Callable[[], SpecialistDefinition]] = {
    "crew_matching":    build_crew_matching,
    "compliance":       build_compliance,
    "travel":           build_travel,
    "port_immigration": build_port_immigration,
    "notification":     build_notification,
}


@dataclass
class HostContext:
    """Per-run context plumbed to every host tool handler."""

    run_id: str


# ---------------------------------------------------------------------------
# spawn_subagent
# ---------------------------------------------------------------------------

SPAWN_SUBAGENT_SCHEMA: dict[str, Any] = {
    "name": "spawn_subagent",
    "description": (
        "Invoke one of the five specialist subagents. Returns the "
        "specialist's typed result plus run stats. The orchestrator MUST "
        "use this rather than touching MCP tools directly.\n\n"
        "Specialist briefs:\n"
        "- crew_matching: {rank, target_date (ISO), target_port, "
        "required_dp_class?, vessel_type?, voyage_context?}\n"
        "- compliance: {run_id, mariner_ids[], target_embark_date (ISO), "
        "target_port, target_port_country, chase_recipient_email, "
        "actually_send_chase}\n"
        "- travel: {run_id, candidate_id, nationality, origin_airport (IATA), "
        "target_airport (IATA), target_port, target_port_country, "
        "embark_date_window_start (ISO), embark_date_window_end (ISO)}\n"
        "- port_immigration: {run_id, target_port_code (UN/LOCODE), "
        "target_port, nationality, embark_date (ISO)}\n"
        "- notification: {run_id, messages: [{step_id, to, audience, "
        "subject, body, template_id?}, ...], sla_timers: [...]}"
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "specialist": {
                "type": "string",
                "enum": list(_SPECIALISTS.keys()),
                "description": "Which specialist to spawn.",
            },
            "brief": {
                "type": "object",
                "description": "The specialist's brief; shape per the "
                               "specialist (see this tool's description).",
            },
        },
        "required": ["specialist", "brief"],
    },
}


async def spawn_subagent_handler(args: dict[str, Any], ctx: HostContext) -> str:
    """Validate brief, invoke the specialist, return its result as JSON.

    If the specialist fails (budget overrun, schema error, internal),
    we return a structured error rather than raising. The orchestrator
    sees this as a tool_result it can branch on.
    """
    specialist_name = args["specialist"]
    raw_brief = args["brief"]

    if specialist_name not in _SPECIALISTS:
        return json.dumps({
            "error": f"unknown specialist {specialist_name!r}; "
                     f"valid: {sorted(_SPECIALISTS)}",
        })

    spec = _SPECIALISTS[specialist_name]()
    try:
        brief_obj = spec.brief_schema.model_validate(raw_brief)
    except Exception as exc:  # noqa: BLE001 -- surface validation errors
        log.error(
            "spawn_subagent_brief_invalid",
            specialist=specialist_name,
            error=str(exc),
            run_id=ctx.run_id,
        )
        return json.dumps({
            "error": "brief failed validation against "
                     f"{spec.brief_schema.__name__}: {exc}",
            "specialist": specialist_name,
        })

    log.info(
        "spawn_subagent",
        specialist=specialist_name,
        run_id=ctx.run_id,
    )
    try:
        result, stats = await run_specialist(spec, brief_obj)
    except BudgetExceededError as exc:
        log.error("spawn_subagent_budget", specialist=specialist_name,
                  error=str(exc), run_id=ctx.run_id)
        return json.dumps({
            "error": f"BudgetExceededError: {exc}",
            "specialist": specialist_name,
        })
    except ResultSchemaError as exc:
        log.error("spawn_subagent_schema", specialist=specialist_name,
                  error=str(exc), run_id=ctx.run_id)
        return json.dumps({
            "error": f"ResultSchemaError: {exc}",
            "specialist": specialist_name,
        })
    except SpecialistError as exc:
        log.error("spawn_subagent_failed", specialist=specialist_name,
                  error=str(exc), run_id=ctx.run_id)
        return json.dumps({
            "error": f"SpecialistError: {exc}",
            "specialist": specialist_name,
        })

    log.info(
        "spawn_subagent_completed",
        specialist=specialist_name,
        steps=stats.steps,
        spend_usd=stats.spend_usd,
        run_id=ctx.run_id,
    )
    return json.dumps({
        "specialist": specialist_name,
        "result": result.model_dump(mode="json"),
        "stats": {
            "steps": stats.steps,
            "input_tokens": stats.input_tokens,
            "output_tokens": stats.output_tokens,
            "spend_usd": round(stats.spend_usd, 4),
        },
    }, default=str)


# ---------------------------------------------------------------------------
# write_audit
# ---------------------------------------------------------------------------

WRITE_AUDIT_SCHEMA: dict[str, Any] = {
    "name": "write_audit",
    "description": (
        "Append an entry to the audit log. Idempotent: a repeated "
        "idempotency_key returns the prior record without inserting. "
        "Use this to capture milestones ('plan_drafted', 'candidate_picked', "
        "'specialist_failed', 'run_completed', etc.) for traceability."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "actor": {
                "type": "string",
                "description": "Who did this. Use 'orchestrator' for "
                               "your own entries.",
            },
            "event": {
                "type": "string",
                "description": "Short event name, snake_case.",
            },
            "payload": {
                "type": "object",
                "description": "Arbitrary structured payload.",
            },
            "step_id": {
                "type": ["string", "null"],
                "description": "Optional step id (e.g. 'phase_2_compliance').",
            },
            "idempotency_key": {
                "type": "string",
                "description": "Format '{run_id}:audit:{step}'. Required.",
            },
        },
        "required": ["actor", "event", "payload", "idempotency_key"],
    },
}


async def write_audit_handler(args: dict[str, Any], ctx: HostContext) -> str:
    actor: str = args["actor"]
    event: str = args["event"]
    payload: dict[str, Any] = args.get("payload") or {}
    step_id: str | None = args.get("step_id")
    idem: str = args["idempotency_key"]

    async with session_scope() as session:
        # Idempotency pre-check (same pattern as notify).
        existing = await session.execute(
            text(
                "SELECT id, event FROM audit_log "
                "WHERE idempotency_key = :k"
            ),
            {"k": idem},
        )
        row = existing.first()
        if row is not None:
            log.info(
                "write_audit_idempotent_replay",
                idempotency_key=idem,
                audit_id=row.id,
                run_id=ctx.run_id,
            )
            return json.dumps({
                "audit_id": row.id,
                "idempotency_key": idem,
                "status": "idempotent_replay",
            })

        # Fresh insert. Note: we can't use `async with session.begin()` here
        # because the SELECT above already auto-began a transaction; the
        # explicit begin() would raise InvalidRequestError. Same fix as
        # approvals.py post_decision.
        result = await session.execute(
            text(
                """
                INSERT INTO audit_log (
                    run_id, step_id, actor, event,
                    payload, idempotency_key
                ) VALUES (
                    :run_id, :step_id, :actor, :event,
                    CAST(:payload AS json), :idem
                )
                RETURNING id
                """
            ),
            {
                "run_id": ctx.run_id,
                "step_id": step_id,
                "actor": actor,
                "event": event,
                "payload": json.dumps(payload),
                "idem": idem,
            },
        )
        audit_id = int(result.scalar_one())
        await session.commit()
    log.info(
        "write_audit",
        idempotency_key=idem,
        audit_id=audit_id,
        # structlog uses 'event' as the canonical message key, so we
        # rename our audit event field to avoid collision.
        audit_event=event,
        run_id=ctx.run_id,
    )
    return json.dumps({
        "audit_id": audit_id,
        "idempotency_key": idem,
        "status": "written",
    })


# ---------------------------------------------------------------------------
# publish_plan
# ---------------------------------------------------------------------------

PUBLISH_PLAN_SCHEMA: dict[str, Any] = {
    "name": "publish_plan",
    "description": (
        "Persist the final PlanArtifact and BLOCK until a human reviewer "
        "decides. The plan is validated against PlanArtifact, persisted to "
        "runs.plan, a row is inserted in approvals (status='pending'), and "
        "an approval-request email is sent to APPROVER_EMAIL with a deep "
        "link. The tool then polls the approvals row until a decision is "
        "made (or until timeout). It RETURNS the decision -- you must "
        "inspect `status` and branch:\n"
        "  status='approved'           -> proceed with audit + finish\n"
        "  status='rejected'           -> write audit + finish as failed\n"
        "  status='changes_requested'  -> write audit + finish (no replan loop yet)\n"
        "  status='timed_out'          -> write audit + finish as failed\n"
        "Call this EXACTLY ONCE at the end of the run."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "plan": {
                "type": "object",
                "description": "PlanArtifact dict per design Appendix B. "
                               "Required keys: run_id, trigger, candidate, "
                               "compliance, itinerary, port_docs, notifications.",
            },
        },
        "required": ["plan"],
    },
}


def _plan_summary(plan: PlanArtifact) -> str:
    """Compose a short human-readable digest for the approval email."""
    candidate = f"{plan.candidate.mariner_id} ({plan.candidate.name or '?'})"
    compliance = plan.compliance.get("overall_status", "?")
    itin = plan.itinerary.get("final_status", "?")
    rebooks = len(plan.itinerary.get("rebooking_events", []) or [])
    port_docs_n = len(plan.port_docs.get("required_documents", []) or [])
    msgs_n = len(plan.notifications.get("dispatched", []) or [])
    return (
        f"Candidate: {candidate}\n"
        f"Compliance: {compliance}\n"
        f"Itinerary: {itin}  (rebookings: {rebooks})\n"
        f"Port docs: {port_docs_n} required\n"
        f"Notifications dispatched: {msgs_n}"
    )


async def publish_plan_handler(args: dict[str, Any], ctx: HostContext) -> str:
    """HITL approval gate.

    Validates plan, persists it, sends approval-request email, polls the
    approvals row until decided (or timed out), returns the decision.
    """
    raw_plan: dict[str, Any] = args["plan"]

    try:
        plan = PlanArtifact.model_validate(raw_plan)
    except Exception as exc:  # noqa: BLE001
        log.error("publish_plan_invalid", error=str(exc), run_id=ctx.run_id)
        return json.dumps({
            "error": f"PlanArtifact validation failed: {exc}",
        })

    if plan.run_id != ctx.run_id:
        log.error(
            "publish_plan_run_id_mismatch",
            plan_run_id=plan.run_id,
            ctx_run_id=ctx.run_id,
        )
        return json.dumps({
            "error": f"plan.run_id ({plan.run_id}) != orchestrator run_id "
                     f"({ctx.run_id}); refusing to publish",
        })

    settings = get_settings()
    plan_json = plan.model_dump(mode="json")
    if plan.assembled_at is None:
        plan_json["assembled_at"] = datetime.now(timezone.utc).isoformat()

    # ---- Resume-safe dedup ----
    # If this run already has a pending approval, return that one rather
    # than minting a new approval_id. Without this, a worker kill while
    # publish_plan was polling would leave the original approval orphaned
    # and create a fresh duplicate on resume. publish_plan is the only
    # host tool whose effect isn't keyed by a caller-supplied
    # idempotency_key, so we dedup on (run_id, status='pending') instead.
    async with session_scope() as session:
        existing = await session.execute(
            text(
                "SELECT id FROM approvals "
                "WHERE run_id = :rid AND status = 'pending' "
                "ORDER BY created_at LIMIT 1"
            ),
            {"rid": ctx.run_id},
        )
        existing_row = existing.first()
    if existing_row is not None:
        approval_id = existing_row.id
        log.info(
            "publish_plan_resume_dedup",
            approval_id=approval_id,
            run_id=ctx.run_id,
        )
        # Skip the insert; fall through to email + poll with the existing id.
        _insert_approval = False
    else:
        approval_id = f"approval_{ctx.run_id}_{uuid.uuid4().hex[:8]}"
        _insert_approval = True

    # Persist plan + (maybe) create approvals row in ONE transaction so a
    # partial write can't leave us with a plan but no inbox entry. On a
    # resume-dedup path we skip the INSERT and just refresh the plan.
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    UPDATE runs
                    SET plan = CAST(:plan AS json),
                        status = 'pending_approval',
                        updated_at = now()
                    WHERE id = :run_id
                    """
                ),
                {"plan": json.dumps(plan_json), "run_id": ctx.run_id},
            )
            if _insert_approval:
                await session.execute(
                    text(
                        """
                        INSERT INTO approvals (id, run_id, artifact, status)
                        VALUES (:id, :run_id, CAST(:plan AS json), 'pending')
                        """
                    ),
                    {
                        "id": approval_id,
                        "run_id": ctx.run_id,
                        "plan": json.dumps(plan_json),
                    },
                )

    from app.telemetry import get_tracer  # local import: avoid module cycles
    tracer = get_tracer()

    # Dispatch the approval-request email. Deep link points the reviewer
    # at the approval page.
    deep_link = f"{settings.ui_url.rstrip('/')}/approve.html?id={approval_id}"
    subject = f"[CCO {ctx.run_id}] Crew-change plan pending review"
    body = (
        f"A crew-change plan is ready for review.\n\n"
        f"Run id:      {ctx.run_id}\n"
        f"Approval id: {approval_id}\n\n"
        f"Review URL:  {deep_link}\n\n"
        f"---- Plan digest ----\n"
        f"{_plan_summary(plan)}\n"
    )
    with tracer.start_as_current_span(
        "orchestrator.publish_plan.email",
        attributes={
            "cco.run_id": ctx.run_id,
            "cco.approval_id": approval_id,
            "cco.email.to": settings.approver_email,
        },
    ) as email_span:
        try:
            await send_email(
                to=settings.approver_email,
                subject=subject,
                body=body,
                headers={
                    "X-CCO-Run-Id": ctx.run_id,
                    "X-CCO-Approval-Id": approval_id,
                    "X-CCO-Kind": "approval_request",
                },
            )
            email_span.set_attribute("cco.email.outcome", "sent")
            log.info("approval_email_sent", approval_id=approval_id,
                     run_id=ctx.run_id, to=settings.approver_email)
        except Exception as exc:  # noqa: BLE001
            # Email failure is recoverable: the approval row exists, a reviewer
            # could still find it via /runs/{run_id}. Log and proceed to poll.
            email_span.set_attribute("cco.email.outcome", "failed")
            email_span.set_attribute("cco.email.error", str(exc))
            log.error("approval_email_failed", approval_id=approval_id,
                      run_id=ctx.run_id, error=str(exc))

    # Poll the approvals row until a decision is made.
    timeout = settings.hitl_approval_timeout_seconds
    interval = settings.hitl_approval_poll_interval_seconds
    deadline = time.monotonic() + timeout
    log.info(
        "publish_plan_waiting",
        approval_id=approval_id,
        run_id=ctx.run_id,
        timeout_seconds=timeout,
        poll_interval_seconds=interval,
    )

    with tracer.start_as_current_span(
        "orchestrator.publish_plan.poll",
        attributes={
            "cco.run_id": ctx.run_id,
            "cco.approval_id": approval_id,
            "cco.timeout_seconds": timeout,
            "cco.poll_interval_seconds": interval,
        },
    ) as poll_span:
        polls = 0
        while time.monotonic() < deadline:
            polls += 1
            await asyncio.sleep(interval)
            async with session_scope() as session:
                res = await session.execute(
                    text(
                        "SELECT status, decision, decided_by, note, decided_at "
                        "FROM approvals WHERE id = :id"
                    ),
                    {"id": approval_id},
                )
                row = res.first()
            if row is None:
                # Catastrophic: approval row disappeared. Should not happen.
                poll_span.set_attribute("cco.poll.outcome", "vanished")
                poll_span.set_attribute("cco.poll.count", polls)
                return json.dumps({
                    "approval_id": approval_id,
                    "status": "error",
                    "error": "approvals row vanished during poll",
                })
            if row.status != "pending":
                poll_span.set_attribute("cco.poll.outcome", row.status)
                poll_span.set_attribute("cco.poll.count", polls)
                log.info(
                    "publish_plan_decided",
                    approval_id=approval_id,
                    run_id=ctx.run_id,
                    status=row.status,
                    decision=row.decision,
                )
                return json.dumps({
                    "approval_id": approval_id,
                    "status": row.status,
                    "decision": row.decision,
                    "decided_by": row.decided_by,
                    "note": row.note,
                    "decided_at": (
                        row.decided_at.isoformat() if row.decided_at else None
                    ),
                })

        # Timeout
        poll_span.set_attribute("cco.poll.outcome", "timed_out")
        poll_span.set_attribute("cco.poll.count", polls)
        log.warning(
            "publish_plan_timed_out",
            approval_id=approval_id,
            run_id=ctx.run_id,
            timeout_seconds=timeout,
        )
        # Mark the approval as timed out so a late reviewer click sees the right state.
        async with session_scope() as session:
            async with session.begin():
                await session.execute(
                    text(
                        """
                        UPDATE approvals
                        SET status = 'timed_out',
                            decided_at = now()
                        WHERE id = :id AND status = 'pending'
                        """
                    ),
                    {"id": approval_id},
                )
        return json.dumps({
            "approval_id": approval_id,
            "status": "timed_out",
            "note": f"no decision after {timeout}s",
        })


# ---------------------------------------------------------------------------
# read_memory
# ---------------------------------------------------------------------------

READ_MEMORY_SCHEMA: dict[str, Any] = {
    "name": "read_memory",
    "description": (
        "Read from one of three memory tiers:\n"
        "  - 'episodic': past completed runs for a vessel "
        "(pass vessel_id). Returns up to `limit` runs, newest first, "
        "with the candidate, status, and embark info for each.\n"
        "  - 'procedural': house compliance rules, notification templates, "
        "and the appended learnings file (memory/*.md). Pass `query` to "
        "filter to one filename (e.g. 'house_compliance.md'), or omit it "
        "to load ALL procedural files.\n"
        "  - 'semantic': pgvector-backed port playbooks and historic "
        "incidents. NOT YET WIRED in this iteration -- returns an empty "
        "list with a 'note' field. Plan accordingly.\n"
        "Call this at run START (procedural + episodic) so the plan is "
        "informed by house rules and prior vessel history."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["episodic", "procedural", "semantic"],
            },
            "vessel_id": {
                "type": ["string", "null"],
                "description": "Required for kind='episodic'.",
            },
            "query": {
                "type": ["string", "null"],
                "description": "For kind='procedural', a filename "
                               "(e.g. 'house_compliance.md') to filter to. "
                               "For kind='semantic', the search query (when wired).",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 5,
            },
        },
        "required": ["kind"],
    },
}


async def _read_episodic(vessel_id: str | None, limit: int) -> dict[str, Any]:
    if not vessel_id:
        return {"kind": "episodic", "error":
                "vessel_id is required for kind='episodic'."}
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                SELECT id, status, trigger_payload, plan, created_at,
                       updated_at
                FROM runs
                WHERE trigger_payload->'vessel'->>'id' = :vid
                  AND status IN ('pending_approval', 'plan_published', 'completed')
                ORDER BY created_at DESC
                LIMIT :lim
                """
            ),
            {"vid": vessel_id, "lim": limit},
        )
        rows = result.all()
    items: list[dict[str, Any]] = []
    for r in rows:
        m = dict(r._mapping)  # noqa: SLF001
        plan = m.get("plan") or {}
        trigger_payload = m.get("trigger_payload") or {}
        candidate = (plan.get("candidate") or {}) if isinstance(plan, dict) else {}
        items.append({
            "run_id": m["id"],
            "status": m["status"],
            "rank": trigger_payload.get("rank"),
            "embark_port": (trigger_payload.get("embark") or {}).get("port"),
            "embark_date": (trigger_payload.get("embark") or {}).get("date"),
            "candidate_mariner_id": candidate.get("mariner_id"),
            "candidate_name": candidate.get("name"),
            "created_at": m["created_at"].isoformat() if m["created_at"] else None,
        })
    return {"kind": "episodic", "vessel_id": vessel_id, "items": items}


def _read_procedural(query: str | None) -> dict[str, Any]:
    mem = _memory_dir()
    if not mem.exists():
        return {"kind": "procedural", "files": {},
                "note": f"memory dir not found: {mem}"}
    files: dict[str, str] = {}
    for path in sorted(mem.glob("*.md")):
        if query and path.name != query:
            continue
        try:
            files[path.name] = path.read_text(encoding="utf-8")
        except OSError as exc:
            files[path.name] = f"(read error: {exc})"
    return {
        "kind": "procedural",
        "files": files,
        "directory": str(mem),
    }


async def read_memory_handler(args: dict[str, Any], ctx: HostContext) -> str:
    kind = args.get("kind")
    vessel_id = args.get("vessel_id")
    query = args.get("query")
    limit = int(args.get("limit") or 5)

    log.info("read_memory", kind=kind, vessel_id=vessel_id,
             query=query, limit=limit, run_id=ctx.run_id)

    if kind == "episodic":
        payload = await _read_episodic(vessel_id, limit)
    elif kind == "procedural":
        payload = _read_procedural(query)
    elif kind == "semantic":
        payload = {
            "kind": "semantic",
            "items": [],
            "note": "semantic memory (pgvector) is not wired in this "
                    "iteration; the documents table is empty and there is "
                    "no embedding pipeline yet. Plan accordingly -- do not "
                    "rely on port playbooks or historic incident retrieval.",
        }
    else:
        payload = {"error": f"unknown kind {kind!r}; "
                            f"valid: ['episodic', 'procedural', 'semantic']"}
    return json.dumps(payload, default=str)


# ---------------------------------------------------------------------------
# write_memory
# ---------------------------------------------------------------------------

WRITE_MEMORY_SCHEMA: dict[str, Any] = {
    "name": "write_memory",
    "description": (
        "Append a one-paragraph learning entry to memory/learnings.md. "
        "Call this ONCE at the very end of a run, AFTER publish_plan has "
        "returned successfully, to capture an observation that would have "
        "been useful at planning time -- e.g. 'PH -> SG transit visa "
        "needed 5 working days; embark window was too tight'.\n"
        "Only kind='procedural' is supported in this iteration. Episodic "
        "memory is auto-written via the trigger endpoint + publish_plan; "
        "semantic memory is not yet wired."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "kind": {
                "type": "string",
                "enum": ["procedural"],
                "description": "Only 'procedural' is supported.",
            },
            "content": {
                "type": "string",
                "description": "One-paragraph learning. Plain prose, no markdown.",
                "minLength": 1,
                "maxLength": 2000,
            },
            "tag": {
                "type": ["string", "null"],
                "description": "Optional short tag (typically run_id). "
                               "Prepended to the section header.",
            },
        },
        "required": ["kind", "content"],
    },
}


async def write_memory_handler(args: dict[str, Any], ctx: HostContext) -> str:
    kind = args.get("kind")
    content: str = (args.get("content") or "").strip()
    tag = args.get("tag") or ctx.run_id

    if kind != "procedural":
        return json.dumps({
            "error": f"write_memory only supports kind='procedural' in this "
                     f"iteration; got {kind!r}",
        })
    if not content:
        return json.dumps({"error": "content must not be empty"})

    mem = _memory_dir()
    mem.mkdir(parents=True, exist_ok=True)
    path = mem / "learnings.md"

    now = datetime.now(timezone.utc)
    block = f"\n## {tag} -- {now.isoformat(timespec='seconds')}\n{content}\n"
    encoded = block.encode("utf-8")

    # Append in BINARY mode so size accounting is consistent across platforms
    # (Windows text mode translates \n -> \r\n on write, which would make
    # len(block) != on-disk bytes appended).
    with path.open("ab") as fh:
        fh.write(encoded)
    size = path.stat().st_size

    log.info(
        "write_memory",
        path=str(path),
        bytes_appended=len(encoded),
        total_size=size,
        tag=tag,
        run_id=ctx.run_id,
    )
    return json.dumps({
        "path": str(path),
        "bytes_appended": len(encoded),
        "total_size": size,
        "tag": tag,
    })


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

HOST_TOOL_SCHEMAS: list[dict[str, Any]] = [
    SPAWN_SUBAGENT_SCHEMA,
    WRITE_AUDIT_SCHEMA,
    PUBLISH_PLAN_SCHEMA,
    READ_MEMORY_SCHEMA,
    WRITE_MEMORY_SCHEMA,
]

HostHandler = Callable[[dict[str, Any], HostContext], Awaitable[str]]

HOST_TOOL_HANDLERS: dict[str, HostHandler] = {
    "spawn_subagent": spawn_subagent_handler,
    "write_audit":    write_audit_handler,
    "publish_plan":   publish_plan_handler,
    "read_memory":    read_memory_handler,
    "write_memory":   write_memory_handler,
}

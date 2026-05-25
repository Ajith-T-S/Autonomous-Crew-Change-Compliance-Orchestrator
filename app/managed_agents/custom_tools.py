"""Custom tools the self-hosted worker exposes to MA agents.

Each tool here is BOTH the implementation (the decorated function) AND
the schema source (the decorator infers JSON schema from type hints).
The same decorated objects are passed to EnvironmentWorker(tools=...);
the matching agent-side spec is produced by `as_agent_tool_param(...)`
when we create the agent in MA.

Phase 1.5 has ONE tool. Phases 2-3 expand to cover every MCP tool we
have today.
"""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime, timezone
from typing import Any

from anthropic.lib.tools import BetaAsyncFunctionTool, beta_async_tool
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger
from app.mail import send_email
from app.settings import get_settings

_log = get_logger("ma.custom_tools")


# ---------------------------------------------------------------------------
# lookup_mariner -- our minimum viable custom tool for Phase 1.5
# ---------------------------------------------------------------------------

# IMPORTANT: tool functions MUST return either a str or a list of content
# blocks (each a dict with "type"). Returning a dict directly causes the
# SDK to iterate it as if its keys were content blocks, then crash with
# `AttributeError: 'str' object has no attribute 'get'`. We return the
# whole payload as a JSON string -- the agent sees it as the tool's text
# output and parses it natively.

@beta_async_tool(
    name="lookup_mariner",
    description=(
        "Look up a mariner by id in the crew database. Returns a JSON "
        "object: {found: bool, mariner: object|null}. On hit, mariner "
        "has id, name, rank, nationality, dp_class, available_from, "
        "last_assignment_at, home_airport. Use when given a specific "
        "mariner id."
    ),
)
async def lookup_mariner(mariner_id: str) -> str:
    """Query our local Postgres for the mariner.

    Args:
        mariner_id: Stable mariner id, e.g. "M001".
    """
    async with session_scope() as session:
        result = await session.execute(
            text(
                "SELECT id, name, rank, nationality, dp_class, "
                "available_from, last_assignment_at, home_airport "
                "FROM mariners WHERE id = :mid"
            ),
            {"mid": mariner_id},
        )
        row = result.first()
    if row is None:
        payload: dict[str, Any] = {"found": False, "mariner": None}
    else:
        payload = {
            "found": True,
            "mariner": {
                "id": row.id,
                "name": row.name,
                "rank": row.rank,
                "nationality": row.nationality,
                "dp_class": row.dp_class,
                "available_from": (
                    row.available_from.isoformat()
                    if row.available_from else None
                ),
                "last_assignment_at": (
                    row.last_assignment_at.isoformat()
                    if row.last_assignment_at else None
                ),
                "home_airport": row.home_airport,
            },
        }
    return json.dumps(payload)


# ---------------------------------------------------------------------------
# list_mariners -- filtered roster lookup (Phase 2: Crew Matching specialist)
# ---------------------------------------------------------------------------

@beta_async_tool(
    name="list_mariners",
    description=(
        "List mariners filtered by rank and/or availability. Returns a "
        "JSON object: {rows: [{id, name, rank, nationality, dp_class, "
        "available_from, last_assignment_at, home_airport}, ...], "
        "count: int}. Pass `rank` to filter to one rank (e.g. 'Chief "
        "Engineer'); pass `available_from` (ISO date string) to limit "
        "to mariners whose available_from <= that date. Pass `limit` to "
        "cap rows (default 20, max 100). Use this to find candidates "
        "when given a rank/date but no specific mariner id."
    ),
)
async def list_mariners(
    rank: str | None = None,
    available_from: str | None = None,
    limit: int = 20,
) -> str:
    """List mariners from local Postgres.

    Args:
        rank: Optional exact rank filter, e.g. "Chief Engineer".
        available_from: Optional ISO date string; returns mariners whose
            available_from <= this date.
        limit: Max rows to return (1..100).
    """
    capped = max(1, min(int(limit), 100))
    clauses: list[str] = []
    params: dict[str, Any] = {"lim": capped}
    if rank:
        clauses.append("rank = :rank")
        params["rank"] = rank
    if available_from:
        clauses.append("available_from <= :avail")
        params["avail"] = available_from
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    sql = text(
        f"SELECT id, name, rank, nationality, dp_class, available_from, "
        f"last_assignment_at, home_airport FROM mariners {where} "
        f"ORDER BY last_assignment_at NULLS FIRST, id LIMIT :lim"
    )
    async with session_scope() as session:
        rows = (await session.execute(sql, params)).all()

    out = {
        "rows": [
            {
                "id": r.id,
                "name": r.name,
                "rank": r.rank,
                "nationality": r.nationality,
                "dp_class": r.dp_class,
                "available_from": (
                    r.available_from.isoformat() if r.available_from else None
                ),
                "last_assignment_at": (
                    r.last_assignment_at.isoformat()
                    if r.last_assignment_at else None
                ),
                "home_airport": r.home_airport,
            }
            for r in rows
        ],
        "count": len(rows),
    }
    return json.dumps(out)


# ---------------------------------------------------------------------------
# check_mariner  (cert_registry equivalent -- Compliance specialist)
# ---------------------------------------------------------------------------

_REQUIRED_CERT_KINDS: tuple[str, ...] = ("stcw", "medical", "vaccination")
_EXPIRY_WARNING_DAYS = 30


@beta_async_tool(
    name="check_mariner",
    description=(
        "Return the certificate report for one mariner, evaluated against "
        "an `as_of` date (defaults to today). Returns JSON: "
        "{mariner_id, mariner_exists, as_of, certificates: [...], "
        "blockers: [kinds expired/missing/non-valid], warnings: [kinds "
        "expiring within 30 days]}. Required cert kinds: stcw, medical, "
        "vaccination."
    ),
)
async def check_mariner(
    mariner_id: str,
    as_of: str | None = None,
) -> str:
    """Evaluate cert validity for one mariner.

    Args:
        mariner_id: e.g. "M001".
        as_of: Optional ISO date string. Defaults to today.
    """
    eval_date = (
        date.fromisoformat(as_of) if as_of else date.today()
    )
    async with session_scope() as session:
        exists_row = (await session.execute(
            text("SELECT 1 FROM mariners WHERE id = :mid"),
            {"mid": mariner_id},
        )).first()
        mariner_exists = exists_row is not None
        if not mariner_exists:
            payload = {
                "mariner_id": mariner_id,
                "mariner_exists": False,
                "as_of": eval_date.isoformat(),
                "certificates": [],
                "blockers": list(_REQUIRED_CERT_KINDS),
                "warnings": [],
            }
            return json.dumps(payload)

        cert_rows = (await session.execute(
            text(
                "SELECT id, kind, status, valid_from, valid_until, attributes "
                "FROM certificates WHERE mariner_id = :mid ORDER BY kind"
            ),
            {"mid": mariner_id},
        )).all()

    by_kind = {r.kind: r for r in cert_rows}
    blockers: list[str] = []
    warnings: list[str] = []
    for kind in _REQUIRED_CERT_KINDS:
        cert = by_kind.get(kind)
        if cert is None:
            blockers.append(kind)
            continue
        if cert.status != "valid":
            blockers.append(kind)
            continue
        if cert.valid_until is not None and cert.valid_until < eval_date:
            blockers.append(kind)
            continue
        if cert.valid_until is not None:
            days = (cert.valid_until - eval_date).days
            if 0 <= days <= _EXPIRY_WARNING_DAYS:
                warnings.append(kind)

    certificates_payload = [
        {
            "id": r.id,
            "kind": r.kind,
            "status": r.status,
            "valid_from": r.valid_from.isoformat() if r.valid_from else None,
            "valid_until": r.valid_until.isoformat() if r.valid_until else None,
        }
        for r in cert_rows
    ]
    return json.dumps({
        "mariner_id": mariner_id,
        "mariner_exists": True,
        "as_of": eval_date.isoformat(),
        "certificates": certificates_payload,
        "blockers": blockers,
        "warnings": warnings,
    })


# ---------------------------------------------------------------------------
# check_visa  (visa_rules equivalent -- Compliance + Travel)
# ---------------------------------------------------------------------------

@beta_async_tool(
    name="check_visa",
    description=(
        "Return visa requirement for (nationality, destination_country). "
        "Returns JSON: {nationality, destination_country, found, requirement, "
        "lead_time_days, notes}. If found=false, NO rule is on file -- treat "
        "as unknown and escalate; do NOT assume visa_free. Names are exact-"
        "match (e.g. 'Philippines', 'Singapore', 'United States')."
    ),
)
async def check_visa(nationality: str, destination_country: str) -> str:
    """Look up visa rule."""
    async with session_scope() as session:
        row = (await session.execute(
            text(
                "SELECT id, requirement, lead_time_days, notes "
                "FROM visa_rules WHERE nationality = :n "
                "AND destination_country = :d"
            ),
            {"n": nationality, "d": destination_country},
        )).first()

    if row is None:
        return json.dumps({
            "nationality": nationality,
            "destination_country": destination_country,
            "found": False,
            "requirement": None,
            "lead_time_days": None,
            "notes": None,
        })
    return json.dumps({
        "nationality": nationality,
        "destination_country": destination_country,
        "found": True,
        "requirement": row.requirement,
        "lead_time_days": row.lead_time_days,
        "notes": row.notes,
    })


# ---------------------------------------------------------------------------
# get_port_brief  (port_rules equivalent -- Port & Immigration)
# ---------------------------------------------------------------------------

@beta_async_tool(
    name="get_port_brief",
    description=(
        "Return embark-doc and restriction rules for a port. Optional "
        "`nationality` applies the rule_kind=embark_doc nationality scoping "
        "(e.g. yellow fever rule applies only to Brazil/Nigeria/Angola). "
        "Returns JSON: {port_code, nationality, port_exists, embark_docs, "
        "restrictions, rule_count}. Each rule has stable `id` for citation. "
        "Port codes: SGSIN, NLRTM, USHOU, AEFJR."
    ),
)
async def get_port_brief(
    port_code: str,
    nationality: str | None = None,
) -> str:
    """Return structured port brief."""
    async with session_scope() as session:
        rows = (await session.execute(
            text(
                "SELECT id, port_code, rule_kind, description, attributes "
                "FROM port_rules WHERE port_code = :pc ORDER BY id"
            ),
            {"pc": port_code},
        )).all()

    if not rows:
        return json.dumps({
            "port_code": port_code,
            "nationality": nationality,
            "port_exists": False,
            "embark_docs": [],
            "restrictions": [],
            "rule_count": 0,
        })

    def applies(r: Any) -> bool:
        if nationality is None:
            return True
        attrs = r.attributes or {}
        scope = attrs.get("applies_to_countries") if isinstance(attrs, dict) else None
        if not scope:
            return True
        return nationality in scope

    filtered = [r for r in rows if applies(r)]
    embark_docs = [
        {"rule_id": r.id, "kind": r.rule_kind, "description": r.description}
        for r in filtered if r.rule_kind == "embark_doc"
    ]
    restrictions = [
        {"rule_id": r.id, "kind": r.rule_kind, "description": r.description}
        for r in filtered if r.rule_kind == "restriction"
    ]
    return json.dumps({
        "port_code": port_code,
        "nationality": nationality,
        "port_exists": True,
        "embark_docs": embark_docs,
        "restrictions": restrictions,
        "rule_count": len(filtered),
    })


# ---------------------------------------------------------------------------
# search_flights  (flight_api equivalent -- Travel)
# ---------------------------------------------------------------------------

@beta_async_tool(
    name="search_flights",
    description=(
        "Search for SCHEDULED flights on a UTC date for a route. Returns "
        "JSON: {rows: [{id, origin, dest, depart_at, arrive_at, carrier, "
        "price_usd, status, attributes}, ...], count}. Already-cancelled "
        "flights are hidden. The agent MUST then call watch_status before "
        "committing to a flight -- a flight that looks fine in search can "
        "cancel between polls (demo behaviour)."
    ),
)
async def search_flights(
    origin: str,
    dest: str,
    departure_date: str,
    limit: int = 20,
) -> str:
    """Search scheduled flights for a route+date.

    Args:
        origin: 3-letter IATA, e.g. "MNL".
        dest:   3-letter IATA, e.g. "SIN".
        departure_date: ISO date string. UTC-date interpretation.
        limit: max rows (1..100), default 20.
    """
    capped = max(1, min(int(limit), 100))
    target = date.fromisoformat(departure_date)
    async with session_scope() as session:
        rows = (await session.execute(
            text(
                "SELECT id, origin, dest, depart_at, arrive_at, carrier, "
                "price_usd, status, attributes FROM flights "
                "WHERE origin = :o AND dest = :d "
                "AND status = 'scheduled' "
                "AND DATE(depart_at AT TIME ZONE 'UTC') = :date "
                "ORDER BY depart_at ASC LIMIT :lim"
            ),
            {"o": origin, "d": dest, "date": target, "lim": capped},
        )).all()
    payload = {
        "rows": [
            {
                "id": r.id,
                "origin": r.origin,
                "dest": r.dest,
                "depart_at": r.depart_at.isoformat() if r.depart_at else None,
                "arrive_at": r.arrive_at.isoformat() if r.arrive_at else None,
                "carrier": r.carrier,
                "price_usd": str(r.price_usd),
                "status": r.status,
            }
            for r in rows
        ],
        "count": len(rows),
    }
    return json.dumps(payload)


# ---------------------------------------------------------------------------
# watch_status  (flight_api equivalent -- Travel)
# ---------------------------------------------------------------------------

# Per-flight watch counter, persists for the lifetime of THIS worker
# process. Module-level so all calls share state. Same demo semantics
# as mcp_servers/flight_api: a flight with attributes.cancel_after_watches=N
# returns on_time for calls 1..N-1, then cancelled for calls >= N.
_WATCH_COUNTS: dict[str, int] = {}


@beta_async_tool(
    name="watch_status",
    description=(
        "Return current operational status for a flight. Returns JSON: "
        "{flight_id, found, state, reason, watch_count}. state is "
        "'on_time' | 'delayed' | 'cancelled' | 'unknown'. Some flights "
        "cancel on the Nth watch (demo cancellation pattern) -- ALWAYS "
        "call watch_status at least twice before committing to a flight."
    ),
)
async def watch_status(flight_id: str) -> str:
    """Return operational status; counter persists within this worker process."""
    async with session_scope() as session:
        row = (await session.execute(
            text(
                "SELECT id, status, attributes FROM flights WHERE id = :fid"
            ),
            {"fid": flight_id},
        )).first()

    if row is None:
        return json.dumps({
            "flight_id": flight_id,
            "found": False,
            "state": "unknown",
            "reason": "flight_id not in registry",
            "watch_count": 0,
        })

    n = _WATCH_COUNTS.get(flight_id, 0) + 1
    _WATCH_COUNTS[flight_id] = n

    attrs = row.attributes or {}
    cancel_after = attrs.get("cancel_after_watches") if isinstance(attrs, dict) else None
    if cancel_after is not None and n >= int(cancel_after):
        return json.dumps({
            "flight_id": flight_id,
            "found": True,
            "state": "cancelled",
            "reason": "injected for demo (watch threshold reached)",
            "watch_count": n,
        })
    if row.status == "cancelled":
        return json.dumps({
            "flight_id": flight_id,
            "found": True,
            "state": "cancelled",
            "reason": "status=cancelled in registry",
            "watch_count": n,
        })
    return json.dumps({
        "flight_id": flight_id,
        "found": True,
        "state": "on_time",
        "reason": None,
        "watch_count": n,
    })


# ---------------------------------------------------------------------------
# send_message  (notify equivalent -- Compliance + Notification)
# ---------------------------------------------------------------------------

@beta_async_tool(
    name="send_message",
    description=(
        "Send an outbound email via the configured SMTP host (MailHog in "
        "dev) AND record paired rows in the messages + audit_log tables. "
        "ALWAYS supply a stable idempotency_key derived from run_id + "
        "step + recipient (e.g. '{run_id}:chase:{mariner_id}'); a "
        "repeated key is a no-op replay returning the prior record. "
        "Returns JSON: {message_id, idempotency_key, status: 'sent' | "
        "'idempotent_replay', to_address, subject, audience, run_id, "
        "sent_at}. audience in {'master','ops','mariner','reviewer','agent'}."
    ),
)
async def send_message(
    to: str,
    subject: str,
    body: str,
    audience: str,
    run_id: str,
    idempotency_key: str,
    template_id: str | None = None,
) -> str:
    """Send and record one email, with idempotency."""
    # Pre-check for an existing message with this idempotency_key.
    async with session_scope() as session:
        existing = (await session.execute(
            text(
                "SELECT id, status, to_address, subject, audience, run_id, "
                "sent_at FROM messages WHERE idempotency_key = :k"
            ),
            {"k": idempotency_key},
        )).first()

    if existing is not None:
        _log.info("idempotent_replay", idempotency_key=idempotency_key,
                  message_id=existing.id, run_id=run_id)
        return json.dumps({
            "message_id": existing.id,
            "idempotency_key": idempotency_key,
            "status": "idempotent_replay",
            "to_address": existing.to_address,
            "subject": existing.subject,
            "audience": existing.audience,
            "run_id": existing.run_id,
            "sent_at": (
                existing.sent_at.isoformat() if existing.sent_at else None
            ),
        })

    # Compose + send via SMTP (MailHog in dev).
    headers = {
        "X-CCO-Run-Id": run_id,
        "X-CCO-Audience": audience,
        "X-CCO-Idempotency-Key": idempotency_key,
    }
    if template_id:
        headers["X-CCO-Template-Id"] = template_id
    sent_at = await send_email(to=to, subject=subject, body=body, headers=headers)

    # Record both rows in one transaction (same SQL as mcp_servers/notify).
    message_id = f"msg_{uuid.uuid4().hex[:12]}"
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO messages (
                        id, run_id, audience, template_id,
                        to_address, subject, body, status,
                        idempotency_key, sent_at
                    ) VALUES (
                        :id, :run_id, :audience, :template_id,
                        :to, :subject, :body, 'sent',
                        :idem, :sent_at
                    )
                    """
                ),
                {
                    "id": message_id, "run_id": run_id, "audience": audience,
                    "template_id": template_id, "to": to, "subject": subject,
                    "body": body, "idem": idempotency_key, "sent_at": sent_at,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO audit_log (
                        run_id, step_id, actor, event,
                        payload, idempotency_key
                    ) VALUES (
                        :run_id, :step_id, 'notify', 'message_sent',
                        CAST(:payload AS json), :idem
                    )
                    """
                ),
                {
                    "run_id": run_id, "step_id": template_id,
                    "payload": json.dumps({
                        "message_id": message_id, "to": to, "audience": audience,
                    }),
                    "idem": idempotency_key,
                },
            )

    _log.info("send_message", to=to, audience=audience, run_id=run_id,
              idempotency_key=idempotency_key, message_id=message_id)
    return json.dumps({
        "message_id": message_id,
        "idempotency_key": idempotency_key,
        "status": "sent",
        "to_address": to,
        "subject": subject,
        "audience": audience,
        "run_id": run_id,
        "sent_at": sent_at.isoformat(),
    })


# ---------------------------------------------------------------------------
# Registry helpers
# ---------------------------------------------------------------------------

#: All decorated tools the worker should expose.
ALL_TOOLS: list[BetaAsyncFunctionTool[Any]] = [
    lookup_mariner,
    list_mariners,
    check_mariner,
    check_visa,
    get_port_brief,
    search_flights,
    watch_status,
    send_message,
]


def _sanitize_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip JSON Schema fields MA's agent endpoint rejects.

    The @beta_async_tool decorator emits a pydantic-style schema that
    includes `additionalProperties: false` and `title` on every field.
    MA's agent.create rejects `additionalProperties` with HTTP 400
    ("Extra inputs are not permitted"). We also drop `title` for
    cleanliness since the agent doesn't need it.
    """
    if not isinstance(schema, dict):
        return schema
    cleaned: dict[str, Any] = {}
    for k, v in schema.items():
        if k in ("additionalProperties", "title"):
            continue
        if isinstance(v, dict):
            cleaned[k] = _sanitize_schema(v)
        elif isinstance(v, list):
            cleaned[k] = [
                _sanitize_schema(item) if isinstance(item, dict) else item
                for item in v
            ]
        else:
            cleaned[k] = v
    return cleaned


def as_agent_tool_param(tool: BetaAsyncFunctionTool[Any]) -> dict[str, Any]:
    """Project a BetaAsyncFunctionTool to the agent-side CustomToolParams.

    The decorator already produced an `input_schema` from type hints; we
    re-shape it into the dict shape `client.beta.agents.create(tools=[...])`
    expects and strip JSON Schema fields MA rejects.
    """
    return {
        "type": "custom",
        "name": tool.name,
        "description": tool.description or "",
        "input_schema": _sanitize_schema(tool.input_schema),
    }


def agent_tools_spec() -> list[dict[str, Any]]:
    """Return the agent.tools list (one CustomToolParams per ALL_TOOLS entry)."""
    return [as_agent_tool_param(t) for t in ALL_TOOLS]

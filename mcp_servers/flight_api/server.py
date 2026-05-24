"""flight_api MCP server -- two tools: search_flights, watch_status.

Mock flight data reads from the `flights` table seeded by seed.load.
There are two distinct cancellation flavors, matching design.md sec 6:

    1. Already-cancelled (status='cancelled' in registry)
       -- hidden from search_flights
       -- watch_status returns state='cancelled' with a registry reason.

    2. Cancel-on-Nth-watch (attributes.cancel_after_watches=N)
       -- appears as scheduled in search_flights
       -- watch_status returns 'on_time' for watch calls 1..N-1
       -- watch_status returns 'cancelled' for watch calls >= N
       -- closes the design's 'second poll' demo branch.

The watch counter is in-process and resets on server restart, which is
the right semantics for the demo: every fresh agent run starts clean.

Run standalone:
    uv run python -m mcp_servers.flight_api.server
"""

from __future__ import annotations

from datetime import date
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from mcp_servers.flight_api.schemas import Flight, FlightStatus

configure_logging()
log = get_logger("mcp.flight_api")

mcp = FastMCP(
    name="flight_api",
    instructions=(
        "Mock flight search + status. Use `search_flights(origin, dest, "
        "date)` to find candidate flights between two IATA codes on a "
        "given UTC date (cancelled flights are hidden). Use "
        "`watch_status(flight_id)` BEFORE committing to a flight and "
        "again before final dispatch -- a flight that looks fine in "
        "search can cancel between poll cycles."
    ),
)

#: Per-flight watch counter, persists for the lifetime of this server
#: process. Module-level so the FastMCP tool handlers share it.
_WATCH_COUNTS: dict[str, int] = {}


_FLIGHT_COLUMNS = (
    "id, origin, dest, depart_at, arrive_at, "
    "carrier, price_usd, status, attributes"
)


def _row_to_flight(row: Any) -> Flight:
    m = dict(row._mapping)  # noqa: SLF001
    # Numeric -> str so JSON serialisation is unambiguous.
    m["price_usd"] = str(m["price_usd"])
    return Flight.model_validate(m)


@mcp.tool()
async def search_flights(
    origin: str,
    dest: str,
    departure_date: date,
    limit: int = 20,
) -> list[Flight]:
    """Search for scheduled flights between two airports on a date.

    Args:
        origin: 3-letter IATA code, e.g. "MNL".
        dest:   3-letter IATA code, e.g. "SIN".
        departure_date: Date interpreted in UTC. A flight is matched
            when DATE(depart_at AT TIME ZONE 'UTC') = departure_date.
        limit: Max rows to return. Defaults to 20, hard cap 100.

    Returns:
        Scheduled flights only -- already-cancelled flights are hidden.
        Sorted by depart_at ascending. Empty list if no flights match.
    """
    capped = max(1, min(limit, 100))
    log.info(
        "search_flights",
        origin=origin,
        dest=dest,
        departure_date=departure_date.isoformat(),
        limit=capped,
    )
    async with session_scope() as session:
        result = await session.execute(
            text(
                f"SELECT {_FLIGHT_COLUMNS} FROM flights "
                "WHERE origin = :o AND dest = :d "
                "AND status = 'scheduled' "
                "AND DATE(depart_at AT TIME ZONE 'UTC') = :date "
                "ORDER BY depart_at ASC LIMIT :lim"
            ),
            {"o": origin, "d": dest, "date": departure_date, "lim": capped},
        )
        rows = result.all()
    return [_row_to_flight(r) for r in rows]


@mcp.tool()
async def watch_status(flight_id: str) -> FlightStatus:
    """Return current operational status for a flight.

    Increments an in-process watch counter for this flight_id. If the
    flight is marked with `attributes.cancel_after_watches=N`, this
    tool returns 'on_time' for calls 1..N-1 and 'cancelled' for calls
    >= N (the demo cancellation pattern).

    Args:
        flight_id: e.g. "F001".

    Returns:
        FlightStatus. `found=False` if the flight id is unknown.
    """
    async with session_scope() as session:
        result = await session.execute(
            text(
                "SELECT id, status, attributes FROM flights WHERE id = :fid"
            ),
            {"fid": flight_id},
        )
        row = result.first()

    if row is None:
        log.info("watch_status", flight_id=flight_id, found=False)
        return FlightStatus(
            flight_id=flight_id,
            found=False,
            state="unknown",
            reason="flight_id not in registry",
            watch_count=0,
        )

    # Tick the watch counter for this flight.
    n = _WATCH_COUNTS.get(flight_id, 0) + 1
    _WATCH_COUNTS[flight_id] = n

    attrs = row.attributes or {}
    cancel_after = attrs.get("cancel_after_watches")
    if cancel_after is not None and n >= int(cancel_after):
        log.info(
            "watch_status",
            flight_id=flight_id,
            state="cancelled",
            reason="demo_injection",
            watch_count=n,
        )
        return FlightStatus(
            flight_id=flight_id,
            found=True,
            state="cancelled",
            reason="injected for demo (watch threshold reached)",
            watch_count=n,
        )

    if row.status == "cancelled":
        log.info(
            "watch_status",
            flight_id=flight_id,
            state="cancelled",
            reason="registry",
            watch_count=n,
        )
        return FlightStatus(
            flight_id=flight_id,
            found=True,
            state="cancelled",
            reason="status=cancelled in registry",
            watch_count=n,
        )

    log.info("watch_status", flight_id=flight_id, state="on_time", watch_count=n)
    return FlightStatus(
        flight_id=flight_id,
        found=True,
        state="on_time",
        reason=None,
        watch_count=n,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

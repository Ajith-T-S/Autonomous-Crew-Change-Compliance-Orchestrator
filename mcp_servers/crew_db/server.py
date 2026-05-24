"""crew_db MCP server -- two tools: lookup_mariner, list_mariners.

Read-only against the `mariners` table seeded into Postgres. Runs over
stdio so the agent runtime can spawn it as a sidecar:

    uv run python -m mcp_servers.crew_db.server

Or, when wired into Managed Agents, the runtime spawns this same command
on its own.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from mcp_servers.crew_db.schemas import ListMarinersRequest, Mariner, MarinerLookupResult

configure_logging()
log = get_logger("mcp.crew_db")

mcp = FastMCP(
    name="crew_db",
    instructions=(
        "Read-only access to the mariner roster. Use `lookup_mariner` when "
        "you have a known mariner id, and `list_mariners` to find candidates "
        "by rank and earliest availability date. This tool never books or "
        "modifies anything."
    ),
)


_MARINER_COLUMNS = (
    "id, name, rank, nationality, dp_class, available_from, "
    "last_assignment_at, home_airport, attributes"
)


def _row_to_mariner(row: Any) -> Mariner:
    """SQLAlchemy Row -> typed Mariner. Keeps the agent's view clean."""
    return Mariner.model_validate(row._mapping)  # noqa: SLF001 -- intentional


@mcp.tool()
async def lookup_mariner(mariner_id: str) -> MarinerLookupResult:
    """Look up a single mariner by id.

    Always returns a MarinerLookupResult; `found=False` and `mariner=None`
    when no mariner with that id exists. This makes the 'not found' case
    explicit data for the agent rather than an absent response.
    """
    log.info("lookup_mariner", mariner_id=mariner_id)
    async with session_scope() as session:
        result = await session.execute(
            text(f"SELECT {_MARINER_COLUMNS} FROM mariners WHERE id = :mid"),
            {"mid": mariner_id},
        )
        row = result.first()
    if row is None:
        return MarinerLookupResult(found=False, mariner=None)
    return MarinerLookupResult(found=True, mariner=_row_to_mariner(row))


@mcp.tool()
async def list_mariners(
    rank: str | None = None,
    available_from: date | None = None,
    limit: int = 50,
) -> list[Mariner]:
    """List mariners, optionally filtered by rank and earliest availability.

    Args:
        rank: Exact rank match, e.g. "Chief Engineer".
        available_from: Only return mariners whose available_from is on or
            before this date (i.e. who can sign on by then). NULL
            available_from values are treated as unknown and excluded
            when this filter is set.
        limit: Cap on rows returned. Defaults to 50, hard max 500.
    """
    # Validate via the request schema so the agent gets a clean 400-style
    # error for nonsense input rather than a SQL traceback.
    req = ListMarinersRequest(rank=rank, available_from=available_from, limit=limit)
    log.info(
        "list_mariners",
        rank=req.rank,
        available_from=req.available_from.isoformat() if req.available_from else None,
        limit=req.limit,
    )

    clauses: list[str] = []
    params: dict[str, Any] = {"lim": req.limit}
    if req.rank is not None:
        clauses.append("rank = :rank")
        params["rank"] = req.rank
    if req.available_from is not None:
        clauses.append("available_from IS NOT NULL AND available_from <= :avail")
        params["avail"] = req.available_from

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = (
        f"SELECT {_MARINER_COLUMNS} FROM mariners {where} "
        "ORDER BY last_assignment_at NULLS FIRST, id LIMIT :lim"
    )

    async with session_scope() as session:
        result = await session.execute(text(sql), params)
        rows = result.all()
    return [_row_to_mariner(r) for r in rows]


def main() -> None:
    """Entry point for `python -m mcp_servers.crew_db.server`."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

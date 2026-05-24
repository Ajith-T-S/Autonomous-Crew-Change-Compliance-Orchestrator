"""visa_rules MCP server -- one tool: check_visa.

Looks up visa requirements between a nationality and a destination
country. Used by Compliance to vet embark-country requirements and by
Travel to vet transit-country requirements on multi-stop itineraries.

Names are exact-match against the seed: 'Philippines', 'India',
'Bulgaria', 'Norway', 'Singapore', 'UAE', 'Netherlands', 'United States'.
Mismatched casing or aliases return found=False.

Run standalone:
    uv run python -m mcp_servers.visa_rules.server
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from mcp_servers.visa_rules.schemas import VisaCheckResult, VisaRule

configure_logging()
log = get_logger("mcp.visa_rules")

mcp = FastMCP(
    name="visa_rules",
    instructions=(
        "Read-only visa requirement lookup. Use `check_visa(nationality, "
        "destination_country)` to learn if a mariner needs a visa for an "
        "embark or transit country. If `found=False`, no rule exists on "
        "file -- treat as unknown and escalate rather than assume visa_free."
    ),
)


_VISA_COLUMNS = (
    "id, nationality, destination_country, requirement, lead_time_days, notes"
)


def _row_to_rule(row: Any) -> VisaRule:
    return VisaRule.model_validate(row._mapping)  # noqa: SLF001


@mcp.tool()
async def check_visa(
    nationality: str,
    destination_country: str,
) -> VisaCheckResult:
    """Return visa requirements for a (nationality, destination) pair.

    Args:
        nationality: Mariner's nationality, exact match. E.g. "Philippines".
        destination_country: Country being entered or transited.
            E.g. "Singapore", "Netherlands", "United States".

    Returns:
        VisaCheckResult. `found=False` if no rule is on file -- caller
        should NOT infer visa_free, just that the system is silent.
    """
    log.info(
        "check_visa",
        nationality=nationality,
        destination_country=destination_country,
    )
    async with session_scope() as session:
        result = await session.execute(
            text(
                f"SELECT {_VISA_COLUMNS} FROM visa_rules "
                "WHERE nationality = :nat AND destination_country = :dst"
            ),
            {"nat": nationality, "dst": destination_country},
        )
        row = result.first()

    if row is None:
        return VisaCheckResult(
            nationality=nationality,
            destination_country=destination_country,
            found=False,
            rule=None,
            requirement=None,
        )
    rule = _row_to_rule(row)
    return VisaCheckResult(
        nationality=nationality,
        destination_country=destination_country,
        found=True,
        rule=rule,
        requirement=rule.requirement,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

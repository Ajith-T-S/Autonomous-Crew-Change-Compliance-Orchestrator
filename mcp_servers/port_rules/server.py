"""port_rules MCP server -- one tool: get_port_brief.

Reads from the `port_rules` table and assembles a structured brief
for the Port & Immigration agent. Filter semantics:

    A rule with `attributes.applies_to_countries = [...]` only applies
    to mariners whose nationality is in that list.
    A rule with no `applies_to_countries` applies universally.

So a Filipino mariner gets all SGSIN rules EXCEPT yellow fever (scoped
to endemic countries); a Brazilian mariner gets yellow fever included.

Run standalone:
    uv run python -m mcp_servers.port_rules.server
"""

from __future__ import annotations

from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from mcp_servers.port_rules.schemas import PortBrief, PortRule

configure_logging()
log = get_logger("mcp.port_rules")

mcp = FastMCP(
    name="port_rules",
    instructions=(
        "Read-only port rules. Use `get_port_brief(port_code, nationality?)` "
        "to get embark-document and restriction rules for a port. Pass the "
        "mariner's nationality so nationality-scoped rules are filtered "
        "appropriately; omit it to see all rules unfiltered."
    ),
)


_RULE_COLUMNS = "id, port_code, rule_kind, description, attributes"


def _row_to_rule(row: Any) -> PortRule:
    return PortRule.model_validate(row._mapping)  # noqa: SLF001


def _applies_to(rule: PortRule, nationality: str | None) -> bool:
    """Return True if the rule applies to a mariner of this nationality.

    - Rule with no `applies_to_countries`: applies universally.
    - Rule scoped to a list: applies only when nationality is in the list.
    - nationality=None: no filter -- all rules pass.
    """
    if nationality is None:
        return True
    scope = (rule.attributes or {}).get("applies_to_countries")
    if not scope:  # missing or empty list
        return True
    return nationality in scope


@mcp.tool()
async def get_port_brief(
    port_code: str,
    nationality: str | None = None,
) -> PortBrief:
    """Return embark-doc + restriction rules for a port.

    Args:
        port_code: UN/LOCODE-style code, e.g. "SGSIN", "NLRTM", "USHOU",
            "AEFJR". Case-sensitive; mismatch yields port_exists=False.
        nationality: Mariner's nationality, exact match against the
            same strings used by crew_db and visa_rules (e.g.
            "Philippines"). If omitted, no nationality filtering happens
            and every rule is returned.

    Returns:
        PortBrief. `port_exists=False` when no rules are on file for
        the port code.
    """
    log.info("get_port_brief", port_code=port_code, nationality=nationality)
    async with session_scope() as session:
        result = await session.execute(
            text(
                f"SELECT {_RULE_COLUMNS} FROM port_rules "
                "WHERE port_code = :pc ORDER BY id"
            ),
            {"pc": port_code},
        )
        rows = result.all()

    if not rows:
        return PortBrief(
            port_code=port_code,
            nationality=nationality,
            port_exists=False,
            embark_docs=[],
            restrictions=[],
            rule_count=0,
        )

    rules = [_row_to_rule(r) for r in rows]
    rules = [r for r in rules if _applies_to(r, nationality)]

    embark_docs = [r for r in rules if r.rule_kind == "embark_doc"]
    restrictions = [r for r in rules if r.rule_kind == "restriction"]

    return PortBrief(
        port_code=port_code,
        nationality=nationality,
        port_exists=True,
        embark_docs=embark_docs,
        restrictions=restrictions,
        rule_count=len(rules),
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

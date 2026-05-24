"""cert_registry MCP server -- one tool: check_mariner.

Reads from the `certificates` table (FK to `mariners`). Returns a
typed report keyed on the supplied `as_of` date so the date math is
deterministic and the agent doesn't spend tokens on it.

Run standalone:
    uv run python -m mcp_servers.cert_registry.server
"""

from __future__ import annotations

from datetime import date
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from mcp_servers.cert_registry.schemas import (
    EXPIRY_WARNING_DAYS,
    REQUIRED_KINDS,
    Certificate,
    MarinerCertReport,
)

configure_logging()
log = get_logger("mcp.cert_registry")

mcp = FastMCP(
    name="cert_registry",
    instructions=(
        "Read-only certificate registry for mariners. Use `check_mariner` "
        "to get the full validity picture for one mariner: blockers, "
        "warnings, and raw certificates. Pass `as_of` to evaluate validity "
        "against a future embark date; omit it to use today. This tool "
        "never modifies certificate state."
    ),
)


_CERT_COLUMNS = (
    "id, mariner_id, kind, status, valid_from, valid_until, attributes"
)


def _row_to_cert(row: Any) -> Certificate:
    return Certificate.model_validate(row._mapping)  # noqa: SLF001


def _evaluate(certs: list[Certificate], as_of: date) -> tuple[list[str], list[str]]:
    """Classify required certs into (blockers, warnings).

    Rules:
      - kind missing entirely -> blocker
      - status != 'valid' -> blocker
      - valid_until < as_of -> blocker (expired)
      - valid_until <= as_of + EXPIRY_WARNING_DAYS -> warning (expiring soon)
    """
    by_kind: dict[str, Certificate] = {c.kind: c for c in certs}
    blockers: list[str] = []
    warnings: list[str] = []

    for kind in REQUIRED_KINDS:
        cert = by_kind.get(kind)
        if cert is None:
            blockers.append(kind)
            continue
        if cert.status != "valid":
            blockers.append(kind)
            continue
        if cert.valid_until is not None and cert.valid_until < as_of:
            blockers.append(kind)
            continue
        if cert.valid_until is not None:
            days = (cert.valid_until - as_of).days
            if 0 <= days <= EXPIRY_WARNING_DAYS:
                warnings.append(kind)

    return blockers, warnings


@mcp.tool()
async def check_mariner(
    mariner_id: str,
    as_of: date | None = None,
) -> MarinerCertReport:
    """Return the full certificate report for one mariner.

    Args:
        mariner_id: The mariner to check, e.g. "M001".
        as_of: Date to evaluate validity against. Defaults to today.
            Pass the target embark date to surface certs that will
            have expired by then.

    Returns:
        MarinerCertReport with blockers (must-fix), warnings (expiring
        soon), and the raw certificate rows.
    """
    eval_date = as_of or date.today()
    log.info(
        "check_mariner",
        mariner_id=mariner_id,
        as_of=eval_date.isoformat(),
    )

    async with session_scope() as session:
        exists_row = await session.execute(
            text("SELECT 1 FROM mariners WHERE id = :mid"),
            {"mid": mariner_id},
        )
        mariner_exists = exists_row.first() is not None

        if not mariner_exists:
            return MarinerCertReport(
                mariner_id=mariner_id,
                mariner_exists=False,
                as_of=eval_date,
                certificates=[],
                blockers=list(REQUIRED_KINDS),  # everything missing
                warnings=[],
            )

        cert_rows = await session.execute(
            text(
                f"SELECT {_CERT_COLUMNS} FROM certificates "
                "WHERE mariner_id = :mid ORDER BY kind"
            ),
            {"mid": mariner_id},
        )
        certs = [_row_to_cert(r) for r in cert_rows.all()]

    blockers, warnings = _evaluate(certs, eval_date)
    return MarinerCertReport(
        mariner_id=mariner_id,
        mariner_exists=True,
        as_of=eval_date,
        certificates=certs,
        blockers=blockers,
        warnings=warnings,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

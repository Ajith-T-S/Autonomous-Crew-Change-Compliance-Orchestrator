r"""Idempotent seed loader.

Strategy:
    Inside ONE transaction:
        1. TRUNCATE (RESTART IDENTITY CASCADE) every table we will write.
        2. Bulk-INSERT the rows from ``seed.data``.

    Running this twice produces the exact same database state -- closing
    the design.md sec 9.4 'Seed data loads idempotently' gate.

    Operational tables (runs, approvals, audit_log, messages, sla_timers)
    and `documents` are NOT touched here. `documents` requires an
    embedding pipeline that lands later.

Run:
    .\make.ps1 seed
    # or
    uv run python -m seed.load
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any, Iterable

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging, get_logger
from seed import data as seed_data

log = get_logger("seed.load")

# Order matters only for the TRUNCATE: certificates first (it FKs to
# mariners). Once truncated we INSERT in dependency order: mariners,
# then certificates; the others are independent.
_TRUNCATE_ORDER = (
    "certificates",
    "mariners",
    "visa_rules",
    "flights",
    "port_rules",
)


async def _truncate(session: AsyncSession) -> None:
    tables = ", ".join(_TRUNCATE_ORDER)
    log.info("truncate", tables=list(_TRUNCATE_ORDER))
    await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


def _prep_attributes(rows: Iterable[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """Serialise dict-valued columns to JSON text for `:col::json` binds.

    asyncpg + SQLAlchemy can do this implicitly when the column type is
    declared via ORM/Core metadata, but we're using raw text() statements
    here so we serialise explicitly. Keeps the SQL readable and the
    behaviour identical across drivers.
    """
    out = []
    for row in rows:
        copy = dict(row)
        val = copy.get(key)
        copy[key] = json.dumps(val) if val is not None else None
        out.append(copy)
    return out


async def _insert_mariners(session: AsyncSession) -> int:
    rows = _prep_attributes(seed_data.MARINERS, "attributes")
    await session.execute(
        text(
            """
            INSERT INTO mariners (
                id, name, rank, nationality, dp_class,
                available_from, last_assignment_at, home_airport, attributes
            ) VALUES (
                :id, :name, :rank, :nationality, :dp_class,
                :available_from, :last_assignment_at, :home_airport,
                CAST(:attributes AS json)
            )
            """
        ),
        rows,
    )
    return len(rows)


async def _insert_certificates(session: AsyncSession) -> int:
    rows = _prep_attributes(seed_data.CERTIFICATES, "attributes")
    await session.execute(
        text(
            """
            INSERT INTO certificates (
                id, mariner_id, kind, status,
                valid_from, valid_until, attributes
            ) VALUES (
                :id, :mariner_id, :kind, :status,
                :valid_from, :valid_until, CAST(:attributes AS json)
            )
            """
        ),
        rows,
    )
    return len(rows)


async def _insert_visa_rules(session: AsyncSession) -> int:
    await session.execute(
        text(
            """
            INSERT INTO visa_rules (
                id, nationality, destination_country,
                requirement, lead_time_days, notes
            ) VALUES (
                :id, :nationality, :destination_country,
                :requirement, :lead_time_days, :notes
            )
            """
        ),
        list(seed_data.VISA_RULES),
    )
    return len(seed_data.VISA_RULES)


async def _insert_flights(session: AsyncSession) -> int:
    # asyncpg validates bind types client-side: a `CAST(:str AS timestamptz)`
    # is rejected before Postgres ever sees it. Parse to aware datetime here.
    rows = [
        {
            **row,
            "depart_at": datetime.fromisoformat(row["depart_at"]),
            "arrive_at": datetime.fromisoformat(row["arrive_at"]),
            "attributes": (
                json.dumps(row["attributes"])
                if row.get("attributes") is not None else None
            ),
        }
        for row in seed_data.FLIGHTS
    ]
    await session.execute(
        text(
            """
            INSERT INTO flights (
                id, origin, dest, depart_at, arrive_at,
                carrier, price_usd, status, attributes
            ) VALUES (
                :id, :origin, :dest, :depart_at, :arrive_at,
                :carrier, :price_usd, :status,
                CAST(:attributes AS json)
            )
            """
        ),
        rows,
    )
    return len(rows)


async def _insert_port_rules(session: AsyncSession) -> int:
    rows = _prep_attributes(seed_data.PORT_RULES, "attributes")
    await session.execute(
        text(
            """
            INSERT INTO port_rules (
                id, port_code, rule_kind, description, attributes
            ) VALUES (
                :id, :port_code, :rule_kind, :description,
                CAST(:attributes AS json)
            )
            """
        ),
        rows,
    )
    return len(rows)


async def load() -> dict[str, int]:
    """Wipe + repopulate the seeded tables. Returns row counts inserted."""
    async with session_scope() as session:
        async with session.begin():  # one transaction for all of it
            await _truncate(session)
            counts = {
                "mariners": await _insert_mariners(session),
                "certificates": await _insert_certificates(session),
                "visa_rules": await _insert_visa_rules(session),
                "flights": await _insert_flights(session),
                "port_rules": await _insert_port_rules(session),
            }
    log.info("seed_loaded", **counts)
    return counts


async def _main() -> None:
    configure_logging()
    counts = await load()
    print("Seed loaded:")
    for table, n in counts.items():
        print(f"  {table:14s} {n:>4d} rows")
    await dispose_engine()


if __name__ == "__main__":
    asyncio.run(_main())

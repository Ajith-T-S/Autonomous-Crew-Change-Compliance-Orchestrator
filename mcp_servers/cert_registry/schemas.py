"""Pydantic I/O schemas for the cert_registry tool surface.

The Compliance agent's whole worldview of certificate health flows
through these types. The 'paranoid, refuses ambiguity' personality
(design.md sec 7.2) is supported by an explicit blockers/warnings
split in the report.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

# A small fixed vocabulary so the agent doesn't have to fan out across
# free-text values it's never seen.
CertKind = Literal["stcw", "medical", "vaccination"]
CertStatus = Literal["valid", "expired", "pending"]

#: Window in which a still-valid cert is flagged as a warning, not a blocker.
EXPIRY_WARNING_DAYS = 30


class Certificate(BaseModel):
    """One row from the `certificates` table, exposed to the agent."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    mariner_id: str
    kind: str = Field(description="e.g. 'stcw', 'medical', 'vaccination'.")
    status: str = Field(description="'valid' | 'expired' | 'pending'.")
    valid_from: date | None = None
    valid_until: date | None = None
    attributes: dict[str, Any] | None = None


class MarinerCertReport(BaseModel):
    """All cert checks for one mariner, evaluated against `as_of`.

    The agent reads `blockers` and `warnings` first; raw `certificates`
    is there for citing specifics or for unusual queries.
    """

    mariner_id: str
    mariner_exists: bool = Field(
        description="False if the mariner id is unknown -- distinguishes "
        "'mariner missing' from 'mariner has no certs'."
    )
    as_of: date = Field(
        description="Date the validity checks were evaluated against."
    )
    certificates: list[Certificate] = Field(
        default_factory=list,
        description="All certificates on file for this mariner.",
    )
    blockers: list[str] = Field(
        default_factory=list,
        description=(
            "Cert kinds that are hard blockers: status != 'valid', "
            "expired before as_of, or missing from the required set."
        ),
    )
    warnings: list[str] = Field(
        default_factory=list,
        description=(
            f"Cert kinds that are still valid but expire within "
            f"{EXPIRY_WARNING_DAYS} days of as_of -- worth chasing."
        ),
    )


#: Kinds we expect every mariner to hold. Missing ones become blockers.
REQUIRED_KINDS: tuple[CertKind, ...] = ("stcw", "medical", "vaccination")

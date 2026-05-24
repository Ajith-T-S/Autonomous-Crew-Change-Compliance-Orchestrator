"""Pydantic I/O schemas for the crew_db tool surface.

CLAUDE.md convention: "pydantic for every tool I/O schema". The agent
sees these schemas as the contract -- anything else the database
happens to store is hidden from the model.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Mariner(BaseModel):
    """A single mariner record returned by the crew_db tool."""

    model_config = ConfigDict(from_attributes=True)

    id: str = Field(description="Stable mariner id, e.g. 'M001'.")
    name: str
    rank: str = Field(description="e.g. 'Chief Engineer', 'Master', 'Second Officer'.")
    nationality: str
    dp_class: str | None = Field(
        default=None,
        description="Dynamic Positioning class ('DP1', 'DP2', 'DP3') if certified.",
    )
    available_from: date | None = Field(
        default=None,
        description="Earliest date the mariner can sign on. None = unknown.",
    )
    last_assignment_at: date | None = Field(
        default=None,
        description="End-date of the most recent assignment; used for fatigue scoring.",
    )
    home_airport: str | None = Field(
        default=None,
        description="IATA code for the mariner's home airport, e.g. 'MNL'.",
    )
    attributes: dict[str, Any] | None = Field(
        default=None,
        description="Free-form extra attributes (years_experience, languages, etc.).",
    )


class MarinerLookupResult(BaseModel):
    """Typed wrapper for lookup_mariner so 'not found' is explicit data
    rather than empty content."""

    found: bool
    mariner: Mariner | None = None


class ListMarinersRequest(BaseModel):
    """Filter shape for list_mariners. All fields optional -- empty = no filter."""

    rank: str | None = Field(
        default=None,
        description="Filter to mariners with this exact rank.",
    )
    available_from: date | None = Field(
        default=None,
        description=(
            "Return mariners whose available_from is on or before this date "
            "(i.e. who can sign on by then)."
        ),
    )
    limit: int = Field(
        default=50, ge=1, le=500, description="Max rows to return. Hard cap 500."
    )

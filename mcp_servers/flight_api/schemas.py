"""Pydantic I/O schemas for the flight_api tool surface.

State vocabulary for FlightStatus is deliberately small and closed
so the Travel agent doesn't have to parse free-text operational jargon.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Closed vocabulary of operational states.
FlightState = Literal["on_time", "delayed", "cancelled", "unknown"]


class Flight(BaseModel):
    """One row from `flights` exposed to the agent."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    origin: str
    dest: str
    depart_at: datetime
    arrive_at: datetime
    carrier: str
    price_usd: str = Field(description="Decimal as string, e.g. '412.00'.")
    status: str = Field(description="Booking status from the registry.")
    attributes: dict[str, Any] | None = None


class FlightStatus(BaseModel):
    """Real-time-ish status snapshot for one flight.

    `found=False` distinguishes 'unknown flight id' from any operational
    state, which the agent should treat as a hard error from the tool.
    `watch_count` lets the agent reason about its own polling cadence
    (and is what drives the demo's 'cancels on Nth watch' behavior).
    """

    flight_id: str
    found: bool
    state: str = Field(
        description="'on_time' | 'delayed' | 'cancelled' | 'unknown'."
    )
    reason: str | None = Field(
        default=None,
        description="Human-readable cause when state in ('cancelled', 'delayed').",
    )
    watch_count: int = Field(
        default=0,
        description=(
            "How many times this server process has been polled for this "
            "flight_id. Resets when the server restarts."
        ),
    )

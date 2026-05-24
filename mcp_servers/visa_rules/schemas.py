"""Pydantic I/O schemas for the visa_rules tool surface.

Used by both Compliance (embark-country check) and Travel (transit-country
checks for multi-stop itineraries).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

#: Closed vocabulary so agents don't have to interpret free text.
VisaRequirement = Literal["visa_free", "transit_visa", "visa_required"]


class VisaRule(BaseModel):
    """One row from `visa_rules` exposed to the agent."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    nationality: str
    destination_country: str
    requirement: str = Field(
        description="'visa_free' | 'transit_visa' | 'visa_required'."
    )
    lead_time_days: int | None = Field(
        default=None,
        description=(
            "Minimum lead time to obtain the visa, in working days. "
            "None when not applicable (visa_free, or rule is silent)."
        ),
    )
    notes: str | None = None


class VisaCheckResult(BaseModel):
    """Typed result of check_visa.

    `found=False` means we have no rule on file for this pair. The agent
    should treat that as 'unknown' -- be conservative (escalate to a human
    or assume visa_required), don't infer visa_free.
    """

    nationality: str
    destination_country: str
    found: bool
    rule: VisaRule | None = None
    requirement: str | None = Field(
        default=None,
        description=(
            "Convenience copy of rule.requirement when found=True; None "
            "when found=False. Lets the agent branch without unwrapping."
        ),
    )

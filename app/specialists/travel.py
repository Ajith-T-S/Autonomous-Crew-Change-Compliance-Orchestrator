"""The Travel Coordination specialist instance.

design.md sec 7.4: budget 10 steps, $0.50; model Sonnet 4.6;
personality 'opportunistic, tries cheapest viable, re-plans on disruption';
tools flight_api (search + watch) + visa_rules.

Behaviorally the most complex specialist: detects flight cancellations
on its second watch_status poll and rebooks autonomously without human
intervention -- closes design.md sec 6 Phase 4.
"""

from __future__ import annotations

from pathlib import Path

from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.schemas import TravelBrief, TravelResult

_PROMPT = Path(__file__).parent / "prompts" / "travel.md"


def build_spec() -> SpecialistDefinition:
    """Return the Travel SpecialistDefinition."""
    return SpecialistDefinition(
        name="travel",
        model=get_settings().specialist_model,
        system_prompt_path=_PROMPT,
        mcp_servers=("flight_api", "visa_rules"),
        allowed_tools=(
            "search_flights",   # flight_api: list flights for a route+date
            "watch_status",     # flight_api: poll for cancellations
            "check_visa",       # visa_rules: destination visa check
        ),
        brief_schema=TravelBrief,
        result_schema=TravelResult,
        max_steps=10,
        max_budget_usd=0.50,
    )

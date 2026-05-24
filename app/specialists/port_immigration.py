"""The Port & Immigration specialist instance.

design.md sec 7.5: budget 5 steps, $0.20; model Sonnet 4.6;
personality 'rules-bound, conservative, cites the rule source';
tools port_rules only.
"""

from __future__ import annotations

from pathlib import Path

from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.schemas import PortImmigrationBrief, PortImmigrationResult

_PROMPT = Path(__file__).parent / "prompts" / "port_immigration.md"


def build_spec() -> SpecialistDefinition:
    """Return the Port & Immigration SpecialistDefinition."""
    return SpecialistDefinition(
        name="port_immigration",
        model=get_settings().specialist_model,
        system_prompt_path=_PROMPT,
        mcp_servers=("port_rules",),
        allowed_tools=(
            "get_port_brief",  # port_rules: the only tool this agent needs
        ),
        brief_schema=PortImmigrationBrief,
        result_schema=PortImmigrationResult,
        max_steps=5,
        max_budget_usd=0.20,
    )

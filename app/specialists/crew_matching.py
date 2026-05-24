"""The Crew Matching specialist instance.

design.md sec 7.3: budget 6 steps, $0.30; model Sonnet 4.6;
personality 'transparent, surfaces ties, lets the orchestrator decide'.
"""

from __future__ import annotations

from pathlib import Path

from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.schemas import CrewMatchingBrief, CrewMatchingResult

_PROMPT = Path(__file__).parent / "prompts" / "crew_matching.md"


def build_spec() -> SpecialistDefinition:
    """Return the Crew Matching SpecialistDefinition.

    Built lazily so the model alias from settings is read at call time
    (lets tests override SPECIALIST_MODEL via env without reloading
    this module).
    """
    return SpecialistDefinition(
        name="crew_matching",
        model=get_settings().specialist_model,
        system_prompt_path=_PROMPT,
        mcp_servers=("crew_db",),
        allowed_tools=("lookup_mariner", "list_mariners"),
        brief_schema=CrewMatchingBrief,
        result_schema=CrewMatchingResult,
        max_steps=6,
        max_budget_usd=0.30,
    )

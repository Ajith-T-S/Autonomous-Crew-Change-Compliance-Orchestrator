"""The Compliance specialist instance.

design.md sec 7.2: budget 8 steps, $0.40; model Sonnet 4.6;
personality 'paranoid, refuses ambiguity, distinguishes blockers from
warnings'; tools cert_registry + crew_db + visa_rules + notify (chase only).
"""

from __future__ import annotations

from pathlib import Path

from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.schemas import ComplianceBrief, ComplianceResult

_PROMPT = Path(__file__).parent / "prompts" / "compliance.md"


def build_spec() -> SpecialistDefinition:
    """Return the Compliance SpecialistDefinition."""
    return SpecialistDefinition(
        name="compliance",
        model=get_settings().specialist_model,
        system_prompt_path=_PROMPT,
        mcp_servers=("crew_db", "cert_registry", "visa_rules", "notify"),
        allowed_tools=(
            "lookup_mariner",   # crew_db: nationality lookup
            "check_mariner",    # cert_registry: cert validity
            "check_visa",       # visa_rules: visa requirement + lead time
            "send_message",     # notify: chase only
        ),
        brief_schema=ComplianceBrief,
        result_schema=ComplianceResult,
        max_steps=8,
        max_budget_usd=0.40,
    )

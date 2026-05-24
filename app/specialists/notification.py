"""The Notification & Escalation specialist instance.

design.md sec 7.6: budget 5 steps, $0.05 (cheapest specialist);
model Haiku 4.5 (fast/cheap for templated dispatch);
personality 'terse, punctual, re-sends with escalation suffix when SLA breaches';
tools notify only.

NOTE: Uses `notification_model` from settings, not `specialist_model`.
CLAUDE.md pins this to claude-haiku-4-5.
"""

from __future__ import annotations

from pathlib import Path

from app.settings import get_settings
from app.specialists.definition import SpecialistDefinition
from app.specialists.schemas import NotificationBrief, NotificationResult

_PROMPT = Path(__file__).parent / "prompts" / "notification.md"


def build_spec() -> SpecialistDefinition:
    """Return the Notification & Escalation SpecialistDefinition."""
    return SpecialistDefinition(
        name="notification",
        model=get_settings().notification_model,
        system_prompt_path=_PROMPT,
        mcp_servers=("notify",),
        allowed_tools=(
            "send_message",  # notify: the only tool this agent needs
        ),
        brief_schema=NotificationBrief,
        result_schema=NotificationResult,
        max_steps=5,
        max_budget_usd=0.05,
    )

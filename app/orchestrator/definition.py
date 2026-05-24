"""OrchestratorDefinition -- the orchestrator's spec.

Parallel to SpecialistDefinition but with host_tool_names instead of
mcp_servers + allowed_tools.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.orchestrator.host_tools import HOST_TOOL_SCHEMAS
from app.orchestrator.schemas import OrchestratorBrief, OrchestratorResult
from app.settings import get_settings

_PROMPT = Path(__file__).parent / "prompts" / "orchestrator.md"


@dataclass
class OrchestratorDefinition:
    name: str
    model: str
    system_prompt_path: Path
    host_tool_schemas: list[dict[str, Any]] = field(default_factory=list)
    brief_schema: type[BaseModel] = OrchestratorBrief
    result_schema: type[BaseModel] = OrchestratorResult
    max_steps: int = 20
    max_budget_usd: float = 2.00

    @property
    def system_prompt(self) -> str:
        return self.system_prompt_path.read_text(encoding="utf-8")


def build_spec() -> OrchestratorDefinition:
    """Return the Master Orchestrator definition."""
    return OrchestratorDefinition(
        name="orchestrator",
        model=get_settings().orchestrator_model,
        system_prompt_path=_PROMPT,
        host_tool_schemas=HOST_TOOL_SCHEMAS,
        brief_schema=OrchestratorBrief,
        result_schema=OrchestratorResult,
        max_steps=20,
        max_budget_usd=2.00,
    )

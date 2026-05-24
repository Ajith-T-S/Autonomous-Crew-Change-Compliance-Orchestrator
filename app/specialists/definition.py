"""SpecialistDefinition -- the contract every specialist subagent honors.

A specialist is data: a system prompt, a tool allowlist, a typed brief
schema, a typed result schema, and a budget. The runner consumes
instances of this dataclass; the orchestrator (when it lands) will
spawn specialists by name from a registry of these.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Type

from pydantic import BaseModel


@dataclass(frozen=True)
class SpecialistDefinition:
    name: str
    model: str
    system_prompt_path: Path
    mcp_servers: tuple[str, ...]
    allowed_tools: tuple[str, ...]
    brief_schema: Type[BaseModel]
    result_schema: Type[BaseModel]
    max_steps: int
    max_budget_usd: float

    @property
    def system_prompt(self) -> str:
        return self.system_prompt_path.read_text(encoding="utf-8")

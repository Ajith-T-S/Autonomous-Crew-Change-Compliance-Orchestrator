"""Pydantic I/O schemas for the port_rules tool surface.

The Port & Immigration agent (design.md sec 7.5) is rules-bound and
conservative and cites the rule source. The PortBrief shape supports
that: it keeps stable rule IDs the agent can name in its output.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

#: Categories of port_rules row -- closed vocabulary.
RuleKind = Literal["embark_doc", "restriction"]


class PortRule(BaseModel):
    """One row from `port_rules` exposed to the agent."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    port_code: str = Field(description="UN/LOCODE-style, e.g. 'SGSIN', 'NLRTM'.")
    rule_kind: str
    description: str
    attributes: dict[str, Any] | None = None


class PortBrief(BaseModel):
    """Structured brief for one port, optionally filtered by nationality.

    `embark_docs` and `restrictions` are pre-split so the agent's brief
    has natural sections. `nationality` is echoed back so the agent can
    cite "as applicable to mariners from X".
    """

    port_code: str
    nationality: str | None = Field(
        default=None,
        description="If supplied, scoped rules that don't apply to this "
                    "nationality are filtered out. Echoed back unchanged.",
    )
    port_exists: bool = Field(
        description="False if no rules are on file for this port code."
    )
    embark_docs: list[PortRule] = Field(default_factory=list)
    restrictions: list[PortRule] = Field(default_factory=list)
    rule_count: int = Field(
        default=0,
        description="Total rules in the brief AFTER nationality filtering.",
    )

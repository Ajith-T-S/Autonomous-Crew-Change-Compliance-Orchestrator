"""Agent builders for each specialist (Phase 2+).

Each builder creates an MA agent with the right system prompt, model,
and custom-tool spec. Agents are versioned in MA, but for the Phase 2
verifier we create-and-archive per run to keep things idempotent.

Production Phase 3+ will lookup-or-create by name and cache the agent_id.

Each specialist's tool subset is enforced HERE: we only register the
tools the specialist's allowlist permits. This mirrors the
`allowed_tools` constraint we had in `SpecialistDefinition`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anthropic

from app.logging_config import get_logger
from app.managed_agents.custom_tools import (
    ALL_TOOLS,
    as_agent_tool_param,
)
from app.settings import get_settings

log = get_logger("ma.agents")

# Where specialist prompts live -- same folder we used in bare-SDK era,
# so the actual text is portable across runtimes.
_PROMPTS_DIR = Path(__file__).resolve().parents[1] / "specialists" / "prompts"


def _load_prompt(name: str) -> str:
    path = _PROMPTS_DIR / f"{name}.md"
    return path.read_text(encoding="utf-8")


def _tools_for(allowed_tool_names: tuple[str, ...]) -> list[dict[str, Any]]:
    """Project the global tool registry to just the named subset."""
    name_to_tool = {t.name: t for t in ALL_TOOLS}
    out = []
    missing = []
    for name in allowed_tool_names:
        if name not in name_to_tool:
            missing.append(name)
            continue
        out.append(as_agent_tool_param(name_to_tool[name]))
    if missing:
        raise RuntimeError(
            f"agent builder references tools not in custom_tools.ALL_TOOLS: "
            f"{missing}. Add them to custom_tools.py first."
        )
    return out


# ---------------------------------------------------------------------------
# Crew Matching specialist
# ---------------------------------------------------------------------------

CREW_MATCHING_NAME = "cco-crew-matching"
CREW_MATCHING_TOOLS: tuple[str, ...] = ("lookup_mariner", "list_mariners")


async def build_crew_matching_agent(
    client: anthropic.AsyncAnthropic,
) -> Any:
    """Create a fresh Crew Matching agent and return it.

    Callers should `await client.beta.agents.archive(agent.id)` when
    done -- agents accumulate quota in MA's storage.
    """
    model = get_settings().specialist_model
    agent = await client.beta.agents.create(
        name=CREW_MATCHING_NAME,
        model=model,
        system=_load_prompt("crew_matching"),
        tools=_tools_for(CREW_MATCHING_TOOLS),
    )
    log.info(
        "agent_created",
        specialist="crew_matching",
        agent_id=agent.id,
        version=agent.version,
        model=model,
        tools=list(CREW_MATCHING_TOOLS),
    )
    return agent


# ---------------------------------------------------------------------------
# Compliance specialist
# ---------------------------------------------------------------------------

COMPLIANCE_NAME = "cco-compliance"
COMPLIANCE_TOOLS: tuple[str, ...] = (
    "lookup_mariner",   # needs nationality for visa check
    "check_mariner",    # cert validity
    "check_visa",       # visa requirement + lead time
    "send_message",     # chase emails (side-effecting)
)


async def build_compliance_agent(
    client: anthropic.AsyncAnthropic,
) -> Any:
    """Create the Compliance specialist agent."""
    model = get_settings().specialist_model
    agent = await client.beta.agents.create(
        name=COMPLIANCE_NAME,
        model=model,
        system=_load_prompt("compliance"),
        tools=_tools_for(COMPLIANCE_TOOLS),
    )
    log.info("agent_created", specialist="compliance",
             agent_id=agent.id, version=agent.version,
             model=model, tools=list(COMPLIANCE_TOOLS))
    return agent


# ---------------------------------------------------------------------------
# Travel Coordination specialist
# ---------------------------------------------------------------------------

TRAVEL_NAME = "cco-travel"
TRAVEL_TOOLS: tuple[str, ...] = (
    "search_flights",   # flight options
    "watch_status",     # cancellation detection (in-process counter in worker)
    "check_visa",       # destination visa
)


async def build_travel_agent(
    client: anthropic.AsyncAnthropic,
) -> Any:
    """Create the Travel Coordination specialist agent."""
    model = get_settings().specialist_model
    agent = await client.beta.agents.create(
        name=TRAVEL_NAME,
        model=model,
        system=_load_prompt("travel"),
        tools=_tools_for(TRAVEL_TOOLS),
    )
    log.info("agent_created", specialist="travel",
             agent_id=agent.id, version=agent.version,
             model=model, tools=list(TRAVEL_TOOLS))
    return agent


# ---------------------------------------------------------------------------
# Port & Immigration specialist
# ---------------------------------------------------------------------------

PORT_IMMIGRATION_NAME = "cco-port-immigration"
PORT_IMMIGRATION_TOOLS: tuple[str, ...] = ("get_port_brief",)


async def build_port_immigration_agent(
    client: anthropic.AsyncAnthropic,
) -> Any:
    """Create the Port & Immigration specialist agent."""
    model = get_settings().specialist_model
    agent = await client.beta.agents.create(
        name=PORT_IMMIGRATION_NAME,
        model=model,
        system=_load_prompt("port_immigration"),
        tools=_tools_for(PORT_IMMIGRATION_TOOLS),
    )
    log.info("agent_created", specialist="port_immigration",
             agent_id=agent.id, version=agent.version,
             model=model, tools=list(PORT_IMMIGRATION_TOOLS))
    return agent


# ---------------------------------------------------------------------------
# Notification & Escalation specialist (uses Haiku, not Sonnet)
# ---------------------------------------------------------------------------

NOTIFICATION_NAME = "cco-notification"
NOTIFICATION_TOOLS: tuple[str, ...] = ("send_message",)


async def build_notification_agent(
    client: anthropic.AsyncAnthropic,
) -> Any:
    """Create the Notification & Escalation specialist agent.

    Uses notification_model (Haiku 4.5 per CLAUDE.md), NOT specialist_model.
    """
    model = get_settings().notification_model
    agent = await client.beta.agents.create(
        name=NOTIFICATION_NAME,
        model=model,
        system=_load_prompt("notification"),
        tools=_tools_for(NOTIFICATION_TOOLS),
    )
    log.info("agent_created", specialist="notification",
             agent_id=agent.id, version=agent.version,
             model=model, tools=list(NOTIFICATION_TOOLS))
    return agent

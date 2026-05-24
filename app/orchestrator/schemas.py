"""Pydantic schemas for the Master Orchestrator.

TriggerRequest is what /trigger accepts.
OrchestratorBrief is what we hand to the agent (run_id + trigger).
PlanArtifact is the JSON shape persisted to runs.plan, per design Appendix B.
OrchestratorResult is the thin envelope the agent returns.
"""

from __future__ import annotations

from datetime import date as _DateT  # avoid clash with EmbarkInfo.date field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Trigger input (POST /trigger body)
# ---------------------------------------------------------------------------

class VesselInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str = Field(description="Stable vessel id, e.g. 'V001'.")
    name: str = Field(description="e.g. 'MV Nordic Aurora'.")
    type: str = Field(description="e.g. 'Chemical Tanker'.")
    flag: str = Field(description="Flag state, ISO country code, e.g. 'BS'.")


class EmbarkInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: str = Field(description="Human-readable, e.g. 'Singapore'.")
    port_code: str = Field(description="UN/LOCODE, e.g. 'SGSIN'.")
    country: str = Field(description="Country for visa lookups.")
    date: _DateT = Field(description="Target embark date.")


class TriggerRequest(BaseModel):
    """Body of POST /trigger -- one crew-change event."""

    model_config = ConfigDict(extra="forbid")

    type: Literal["contract_ending", "new_voyage", "emergency"]
    vessel: VesselInfo
    rank: str = Field(description="e.g. 'Chief Engineer'.")
    embark: EmbarkInfo
    required_dp_class: str | None = Field(
        default=None,
        description="e.g. 'DP2', 'DP3'. None if no DP requirement.",
    )
    requested_by: str | None = Field(
        default=None,
        description="Human who initiated the trigger (audit trail).",
    )
    notes: str | None = None


# ---------------------------------------------------------------------------
# Orchestrator brief (what run_orchestrator gets)
# ---------------------------------------------------------------------------

class OrchestratorBrief(BaseModel):
    """Inputs to one orchestrator run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    trigger: TriggerRequest


# ---------------------------------------------------------------------------
# Plan artifact (design Appendix B) -- persisted to runs.plan
# ---------------------------------------------------------------------------

class CandidatePick(BaseModel):
    """Which mariner was chosen and why."""

    model_config = ConfigDict(extra="forbid")
    mariner_id: str
    name: str | None = None
    nationality: str | None = None
    rank_score: float
    rationale: str = Field(min_length=1)


class PlanArtifact(BaseModel):
    """Final plan artifact written by publish_plan.

    Shape per design.md Appendix B. The orchestrator assembles this from
    specialist results; we store it as JSON on runs.plan and surface it
    through the approval UI and audit log.
    """

    model_config = ConfigDict(extra="forbid")

    run_id: str
    trigger: TriggerRequest
    candidate: CandidatePick

    # Each of the four below is the specialist's result dict, persisted
    # verbatim. We use `dict` rather than the typed specialist result so
    # PlanArtifact stays decoupled from app.specialists.schemas.
    compliance: dict[str, Any] = Field(
        description="Verbatim ComplianceResult from the Compliance subagent."
    )
    itinerary: dict[str, Any] = Field(
        description="Verbatim TravelResult from the Travel subagent."
    )
    port_docs: dict[str, Any] = Field(
        description="Verbatim PortImmigrationResult from Port & Immigration."
    )
    notifications: dict[str, Any] = Field(
        description="Verbatim NotificationResult from the Notification subagent."
    )

    # Filled when the HITL gate is wired; null in this iteration.
    approval: dict[str, Any] | None = None

    # Optional rollups -- filled by the orchestrator if it tracks them.
    audit_log_id: int | None = None
    cost_usd: float | None = None
    wall_clock_sec: int | None = None
    assembled_at: datetime | None = None


# ---------------------------------------------------------------------------
# Orchestrator result -- thin envelope; the meat is in runs.plan
# ---------------------------------------------------------------------------

class OrchestratorResult(BaseModel):
    """What the orchestrator's run_agent loop returns when it finishes."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: Literal[
        "plan_published",     # publish_plan called successfully
        "pending_approval",   # plan published, awaiting HITL
        "failed",             # specialist or other unrecoverable error
    ]
    summary: str = Field(
        min_length=1,
        description="One paragraph rolling up what happened in this run.",
    )
    plan_artifact_persisted: bool = Field(
        description="True when the plan was written to runs.plan."
    )

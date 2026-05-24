"""I/O schemas for specialist subagents.

Each specialist has a `brief_schema` (what the orchestrator hands it)
and a `result_schema` (what it returns). Pydantic enforces the contract
on both sides; the runner refuses to return a result that doesn't
parse.
"""

from __future__ import annotations

from datetime import date, datetime  # noqa: F401 -- datetime used by FlightLeg

from pydantic import BaseModel, ConfigDict, Field


# ---------------------------------------------------------------------------
# Crew Matching
# ---------------------------------------------------------------------------

class CrewMatchingBrief(BaseModel):
    """Brief the orchestrator hands to Crew Matching."""

    model_config = ConfigDict(extra="forbid")

    rank: str = Field(description="Required rank, e.g. 'Chief Engineer'.")
    vessel_type: str = Field(description="e.g. 'chemical tanker', 'bulk carrier'.")
    target_date: date = Field(
        description="Earliest required sign-on date. Candidates must be "
        "available on or before this date."
    )
    target_port: str = Field(description="Embark port, e.g. 'Singapore'.")
    dp_class_required: str | None = Field(
        default=None,
        description="Minimum DP class required: 'DP1' | 'DP2' | 'DP3'. "
        "Omit if DP is not relevant for this rank.",
    )
    nationality_preference: str | None = Field(
        default=None,
        description="Voyage-specific nationality fit, e.g. for charterer-"
        "imposed quotas. Soft signal, not a hard filter.",
    )
    voyage_context: str | None = Field(
        default=None, description="Free-form notes about the upcoming voyage."
    )


class CandidateScore(BaseModel):
    """One ranked candidate with transparent score breakdown."""

    mariner_id: str
    name: str
    rank: str
    nationality: str
    dp_class: str | None = None
    available_from: date | None = None
    last_assignment_at: date | None = None
    home_airport: str | None = None
    fatigue_score: float = Field(
        ge=0.0, le=1.0,
        description="0..1, higher = more rested (longer since last assignment).",
    )
    dp_match: bool = Field(
        description="True if mariner's DP class meets or exceeds requirement, "
        "or no DP requirement was specified."
    )
    nationality_fit_score: float = Field(
        ge=0.0, le=1.0,
        description="1.0 when nationality matches preference, 0.7 otherwise.",
    )
    overall_score: float = Field(
        ge=0.0, le=1.0,
        description="Composite, typically mean of the three component scores.",
    )
    rationale: str = Field(
        min_length=1,
        description="One- to three-sentence transparent explanation of the ranking.",
    )


class RejectedCandidate(BaseModel):
    mariner_id: str
    reason: str = Field(
        min_length=1,
        description="Why this mariner was not in the top 3 (e.g. 'wrong rank', "
        "'unavailable until 2026-07-01', 'DP class insufficient').",
    )


class CrewMatchingResult(BaseModel):
    """Crew Matching's final return to the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    rank: str
    target_date: date
    target_port: str
    candidates: list[CandidateScore] = Field(
        default_factory=list,
        max_length=3,
        description="Top 3 by overall_score. Empty if no candidates qualify.",
    )
    rejected: list[RejectedCandidate] = Field(
        default_factory=list,
        description="Mariners considered but excluded, with rationale.",
    )
    summary: str = Field(
        min_length=1,
        description="One-sentence rollup for the orchestrator. Surface ties "
        "explicitly. Never recommend a single winner -- the orchestrator picks.",
    )


# ---------------------------------------------------------------------------
# Compliance
# ---------------------------------------------------------------------------

class ComplianceBrief(BaseModel):
    """Brief the orchestrator hands to Compliance."""

    model_config = ConfigDict(extra="forbid")

    run_id: str = Field(
        description="Active run id. The agent MUST use this to construct "
        "idempotency_key values for any notify calls."
    )
    mariner_ids: list[str] = Field(
        min_length=1,
        description="Mariners to evaluate, typically the Crew Matching "
        "shortlist (1..3 mariners).",
    )
    target_embark_date: date = Field(
        description="Date used for cert validity evaluation (passed as "
        "`as_of` to cert_registry)."
    )
    target_port: str = Field(description="Embark port name, e.g. 'Singapore'.")
    target_port_country: str = Field(
        description="Country corresponding to target_port, e.g. 'Singapore', "
        "'Netherlands'. Used for visa_rules lookups."
    )
    chase_recipient_email: str = Field(
        description="Email address that receives chase notifications "
        "(typically the crewing manager)."
    )
    actually_send_chase: bool = Field(
        default=True,
        description="If False, the agent should still plan chase actions in "
        "the result but NOT call notify.send_message. Useful for plan-only "
        "rehearsals.",
    )


class CertCheck(BaseModel):
    """One cert kind's evaluation."""

    kind: str = Field(description="'stcw' | 'medical' | 'vaccination'.")
    status: str = Field(
        description="'valid' | 'expiring_soon' | 'expired' | 'missing' | "
        "'not_valid'."
    )
    valid_until: date | None = None
    detail: str = Field(
        min_length=1,
        description="One-sentence human-readable explanation citing the "
        "underlying cert_registry result.",
    )


class VisaCheck(BaseModel):
    """Visa evaluation for one mariner against the target port country."""

    nationality: str
    destination_country: str
    requirement: str = Field(
        description="'visa_free' | 'transit_visa' | 'visa_required' | 'unknown'."
    )
    lead_time_days: int | None = None
    sufficient_lead_time: bool = Field(
        description="True if there are enough days between today and the "
        "target embark date to satisfy lead_time_days, OR no lead time is "
        "required, OR no rule is on file (then False -- be paranoid)."
    )
    detail: str = Field(min_length=1)


class ChaseAction(BaseModel):
    """One chase email dispatched (or planned, if actually_send_chase=False)."""

    mariner_id: str
    cert_kind: str = Field(
        description="What was being chased: 'stcw', 'medical', etc. Or "
        "'visa' for visa-related chases."
    )
    idempotency_key: str = Field(
        description="Stable key derived from run_id; format "
        "'{run_id}:chase:{mariner_id}:{cert_kind}'."
    )
    to_address: str
    message_id: str | None = Field(
        default=None,
        description="Returned by notify on actual send. None when "
        "actually_send_chase=False (planned-only).",
    )
    planned_only: bool = Field(
        default=False,
        description="True when the chase was logged in the result but not "
        "actually dispatched (actually_send_chase was False).",
    )


class MarinerComplianceReport(BaseModel):
    """Per-mariner sub-report."""

    mariner_id: str
    mariner_exists: bool
    nationality: str | None = None
    cert_checks: list[CertCheck] = Field(default_factory=list)
    visa_check: VisaCheck | None = None
    blockers: list[str] = Field(
        default_factory=list,
        description="High-level blocker labels: e.g. ['stcw expired', "
        "'visa unknown']. The detail per check carries the full reasoning.",
    )
    warnings: list[str] = Field(
        default_factory=list,
        description="Soft issues: e.g. ['medical expiring in 5 days'].",
    )
    chase_actions: list[ChaseAction] = Field(default_factory=list)


class ComplianceResult(BaseModel):
    """Compliance's final return to the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    target_embark_date: date
    target_port: str
    per_mariner: list[MarinerComplianceReport] = Field(min_length=1)
    overall_status: str = Field(
        description="'all_clear' | 'warnings_only' | 'blockers_exist'."
    )
    summary: str = Field(
        min_length=1,
        description="One-paragraph rollup for the orchestrator. Name each "
        "mariner's headline status and any chase actions taken.",
    )


# ---------------------------------------------------------------------------
# Travel Coordination
# ---------------------------------------------------------------------------

class TravelBrief(BaseModel):
    """Brief the orchestrator hands to Travel for one candidate routing."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    candidate_id: str = Field(description="Mariner being routed, e.g. 'M001'.")
    nationality: str = Field(
        description="Mariner nationality (Travel can't query crew_db -- "
        "the orchestrator MUST supply this for visa lookups).",
    )
    origin_airport: str = Field(description="3-letter IATA, e.g. 'MNL'.")
    target_airport: str = Field(description="3-letter IATA, e.g. 'SIN'.")
    target_port: str = Field(description="Human-readable port, e.g. 'Singapore'.")
    target_port_country: str = Field(
        description="Country for visa lookups, e.g. 'Singapore'."
    )
    embark_date_window_start: date = Field(
        description="Earliest acceptable arrival date in destination."
    )
    embark_date_window_end: date = Field(
        description="Latest acceptable arrival date in destination."
    )


class FlightLeg(BaseModel):
    """One leg of an itinerary. Demo routes are single-leg; the list shape
    leaves room for multi-stop without a schema change."""

    flight_id: str
    origin: str
    dest: str
    depart_at: datetime
    arrive_at: datetime
    carrier: str
    price_usd: str


class TransitVisaNote(BaseModel):
    """One visa check for the itinerary (typically just destination country
    for direct routes)."""

    country: str
    requirement: str = Field(
        description="'visa_free' | 'transit_visa' | 'visa_required' | 'unknown'."
    )
    lead_time_days: int | None = None
    detail: str = Field(min_length=1)


class RebookingEvent(BaseModel):
    """A flight cancellation observed via watch_status and the agent's
    replacement decision. The orchestrator reads this to understand
    rebooking decisions made autonomously."""

    cancelled_flight_id: str
    cancelled_at_watch_count: int = Field(
        ge=1,
        description="Which poll surfaced the cancellation (1-indexed).",
    )
    cancellation_reason: str
    replacement_flight_id: str | None = Field(
        default=None,
        description="The chosen replacement; null if no viable option remained.",
    )
    decision_rationale: str = Field(
        min_length=1,
        description="One sentence: 'next cheapest by $X', 'only remaining "
        "option', etc.",
    )


class TravelResult(BaseModel):
    """Travel's final return to the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    candidate_id: str
    origin_airport: str
    target_airport: str
    target_port: str
    target_port_country: str
    embark_date_window_start: date
    embark_date_window_end: date

    chosen_itinerary: list[FlightLeg] = Field(
        default_factory=list,
        description="Ordered legs of the final itinerary. Empty when "
        "final_status='no_viable_option'.",
    )
    chosen_itinerary_total_usd: str = Field(
        default="0.00",
        description="Sum of leg prices as a decimal string.",
    )
    transit_visa_notes: list[TransitVisaNote] = Field(default_factory=list)
    rebooking_events: list[RebookingEvent] = Field(default_factory=list)

    final_status: str = Field(
        description="'on_time' | 'rebooked' | 'no_viable_option'."
    )
    summary: str = Field(
        min_length=1,
        description="One-paragraph rollup naming the chosen flight(s), "
        "transit visas, and any rebooking events.",
    )


# ---------------------------------------------------------------------------
# Port & Immigration
# ---------------------------------------------------------------------------

class PortImmigrationBrief(BaseModel):
    """Brief the orchestrator hands to Port & Immigration."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    target_port_code: str = Field(
        description="UN/LOCODE-style code passed to get_port_brief, "
        "e.g. 'SGSIN', 'NLRTM', 'USHOU', 'AEFJR'.",
    )
    target_port: str = Field(
        description="Human-readable port name for the result summary, "
        "e.g. 'Singapore'.",
    )
    nationality: str = Field(
        description="Mariner nationality, used for the nationality "
        "filter on get_port_brief.",
    )
    embark_date: date = Field(
        description="Target embark date. Currently informational only "
        "(no seeded rules are date-scoped); included for forward "
        "compatibility and for citation in the result summary.",
    )


class PortRequirement(BaseModel):
    """One actionable item the agent surfaces to the orchestrator.

    Carries the originating `rule_id` so a human reviewer (or the audit
    log) can trace the requirement back to the port_rules seed.
    """

    rule_id: str = Field(description="e.g. 'P001'. Lets a reviewer cite.")
    kind: str = Field(description="'embark_doc' | 'restriction'.")
    description: str = Field(min_length=1)


class PortImmigrationResult(BaseModel):
    """Port & Immigration's final return to the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    target_port_code: str
    target_port: str
    nationality: str
    embark_date: date
    port_exists: bool = Field(
        description="False when the port code has no rules on file; "
        "the orchestrator should treat this as a hard blocker.",
    )
    required_documents: list[PortRequirement] = Field(
        default_factory=list,
        description="Embark documents the mariner must hold at boarding.",
    )
    restrictions: list[PortRequirement] = Field(
        default_factory=list,
        description="Local operational restrictions (timing, escorts, etc.).",
    )
    summary: str = Field(
        min_length=1,
        description="One-paragraph rollup citing rule ids the orchestrator "
        "(and the plan artifact) can reference.",
    )


# ---------------------------------------------------------------------------
# Notification & Escalation
# ---------------------------------------------------------------------------

class NotificationItem(BaseModel):
    """One outbound message in a notification batch.

    Body is composed by the orchestrator. Notification does NOT rewrite
    bodies -- it's a dispatch loop, not an author.
    """

    model_config = ConfigDict(extra="forbid")

    step_id: str = Field(
        min_length=1, max_length=64,
        description="Disambiguates messages within one run. The agent "
        "MUST derive idempotency_key as '{run_id}:notify:{step_id}'.",
    )
    to: str = Field(description="Recipient email; validated by notify tool.")
    audience: str = Field(
        description="One of: master, ops, mariner, reviewer, agent."
    )
    subject: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1)
    template_id: str | None = Field(default=None, max_length=64)


class SlaTimerSpec(BaseModel):
    """One SLA timer the orchestrator wants armed alongside a message.

    Notification does NOT actually schedule timers in this iteration --
    the system has no scheduler yet. The agent ECHOES these into the
    result (as `SlaTimerScheduled`) so the orchestrator can arm them
    when a scheduler lands.
    """

    model_config = ConfigDict(extra="forbid")

    message_step_id: str = Field(
        description="step_id of the NotificationItem this timer relates to."
    )
    due_in_hours: int = Field(ge=1, le=720)
    kind: str = Field(
        description="'ack' | 'reminder' | 'escalation'."
    )


class NotificationBrief(BaseModel):
    """Brief the orchestrator hands to Notification."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    messages: list[NotificationItem] = Field(
        min_length=1,
        description="One or more pre-composed messages to dispatch in order.",
    )
    sla_timers: list[SlaTimerSpec] = Field(
        default_factory=list,
        description="Optional SLA timers to record; not actually scheduled.",
    )


class DispatchedMessage(BaseModel):
    """One result row from a send_message call."""

    step_id: str
    to_address: str
    audience: str
    subject: str
    template_id: str | None = None
    idempotency_key: str = Field(
        description="Always exactly '{run_id}:notify:{step_id}'."
    )
    message_id: str
    status: str = Field(description="'sent' | 'idempotent_replay'.")
    sent_at: datetime | None = None


class SlaTimerScheduled(BaseModel):
    """Echo of a SlaTimerSpec, annotated to make it clear no scheduler
    actually armed it."""

    message_step_id: str
    kind: str
    due_in_hours: int
    note: str = Field(
        default="queued for armament after dispatch (no scheduler wired)",
        description="Honest marker that this is a record, not a live timer.",
    )


class NotificationResult(BaseModel):
    """Notification's final return to the orchestrator."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    dispatched: list[DispatchedMessage] = Field(default_factory=list)
    sla_timers_scheduled: list[SlaTimerScheduled] = Field(default_factory=list)
    summary: str = Field(
        min_length=1,
        description="One short line. Terse personality. Names the count "
        "of messages dispatched and recipients.",
    )

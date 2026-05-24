**DEMO IMPLEMENTATION DOC**

**Autonomous Crew Change & Compliance Orchestrator**

*Built on Claude Managed Agents --- multi-agent prototype for maritime
crewing*

**Version:** Demo v0.2 **Date:** 2026-05-23 **Status:** Pre-prototype
design

# 1. Executive summary

This document specifies a demo-grade prototype of an Autonomous Crew
Change & Compliance Orchestrator built on Claude Managed Agents. The
system uses a Master Orchestrator agent to plan and coordinate five
specialist sub-agents (Compliance, Crew Matching, Travel Coordination,
Port & Immigration, Notification & Escalation) that together produce an
approved crew-change plan from a single trigger event.

The intent is to show the agentic pattern end-to-end on a realistic
scenario --- not to ship a production system. External integrations
(crew database, certificate registry, flight booking, port rules,
notifications) are mocked. State and semantic memory both live in a
single Postgres instance (with the pgvector extension). A single
human-in-the-loop gate is included to demonstrate the approval pattern.

> *Target demo: a 10--15 minute live walkthrough where one trigger event
> drives an end-to-end plan, including an email-triggered web approval
> pause, against a seeded fleet of three vessels.*

### What this demo proves

- Multi-agent delegation works with the Claude Managed Agents harness,
  including parallel subagents and isolated context per role.

- Long-running workflow state survives a worker restart and a multi-hour
  human approval pause.

- Compliance validation, document chasing, and exception handling are
  driven autonomously, with the orchestrator escalating only when
  needed.

- A demo-quality system can be built in a single focused day on this
  stack, with a clear path to harden it for production later.

### What it does not prove (deferred to production)

- Live integrations with real crew, certificate, visa, flight, port, or
  notification systems.

- Production-grade security, multi-tenancy, regional data residency, or
  audit certification.

- Scale and reliability at fleet level (target: works on a single seeded
  fleet, sequential demo runs).

# 2. Business problem

Maritime crewing teams coordinate crew changes by hand across at least
seven independent dimensions: crew rotation schedules, visa and travel
approvals, medical validity, STCW certification compliance,
port-specific restrictions, flight booking coordination, and relief crew
availability. The work is fragmented across systems and time-zones, and
is highly time-sensitive --- a single missed step can cascade into
vessel detention, compliance violations, crew fatigue exposure, and
outsized operational cost.

The crewing manager today is effectively running an orchestration loop
in their head, querying disparate systems, chasing missing documents,
and rebooking around disruptions. That loop is exactly the shape an
agentic system handles well --- multi-step, multi-tool, with branching
and waits --- provided the agent can be trusted to escalate when it
should and stop when it must.

### Concrete pain points addressed in the demo

- A trigger event (contract ending, new voyage, emergency replacement)
  currently sets off hours of manual coordination --- the demo collapses
  this to minutes of agent work plus one human approval.

- Missing or expired documents are typically discovered late; the
  Compliance agent surfaces them up-front and chases them autonomously.

- Flight + visa + port-rule conflicts are usually caught by experienced
  humans only; the demo shows the Travel and Port agents catching them
  at plan-assembly time.

- Decisions and rationale live in inboxes and spreadsheets today; the
  demo writes an append-only audit log keyed to each crew-change event.

# 3. Why Claude Managed Agents for this demo

Claude Managed Agents (the hosted Agent SDK product line) gives us the
agent harness, sandbox, session durability, and built-in tools without
standing up that infrastructure ourselves. For a demo with a two-week
budget, that trade is decisive: we spend our time on the use case
(agents, prompts, tools) rather than on plumbing (session WAL, worker
pools, sandbox isolation).

### Capabilities we get for free

  -----------------------------------------------------------------------
  **Capability**         **How it serves this demo**
  ---------------------- ------------------------------------------------
  Agent loop + subagents Master Orchestrator spawns Compliance, Crew
                         Matching, Travel, Port, Notification as
                         subagents with isolated context.

  Session durability     A run that pauses for human approval survives
                         across hours and worker restarts without custom
                         WAL code.

  Hooks (pre-tool,       Used for the HITL approval gate and for
  on-error)              retry/fallback on mock tool failures.

  Built-in tools         Used by the orchestrator to write the plan
  (read/write)           artifact and the audit log.

  MCP server interface   Each of our six demo tools is exposed as an MCP
                         server --- same shape as how production tools
                         will be wired.

  Permission modes       We can run the demo in plan-then-execute mode so
                         reviewers can see the orchestrator\'s plan
                         before any tool fires.

  Budgets and            Per-run step/cost caps protect the demo from
  kill-switches          runaway loops during the live walkthrough.
  -----------------------------------------------------------------------

### Trade-offs we accept for the demo

- Model lock-in to Claude --- acceptable for a demo; production may
  revisit via a model router.

- Hosted sandbox rather than self-hosted --- fewer ops, but a data-flow
  review would be required before any real production use with real crew
  PII.

- Observability via the Managed Agents trace UI plus Langfuse --- enough
  for a demo readout; deeper SRE tooling deferred.

# 4. Technology stack

The stack is deliberately small. Every component is either a managed
service or a single Python process, so the team spends its time on agent
design and prompts rather than on infrastructure.

## 4.1 Stack at a glance

  ----------------------------------------------------------------------------------
  **Layer**          **Choice**                      **Why for the demo**
  ------------------ ------------------------------- -------------------------------
  Agent runtime      Claude Managed Agents (beta)    Anthropic runs the agent loop +
                     ---                             sandbox; we skip building
                     \`managed-agents-2026-04-01\`   session durability, container
                                                     isolation, and tool execution
                                                     ourselves.

  Local dev loop     Claude Agent SDK (Python)       Same harness as Managed Agents
                                                     but runs in our process; lets
                                                     engineers iterate on prompts
                                                     without a cloud round-trip.

  Primary model      Claude Opus 4.7 (orchestrator)  Best plan-and-delegate quality;
                                                     we use it on the orchestrator
                                                     only to keep cost down.

  Specialist model   Claude Sonnet 4.6 (Compliance,  Strong tool-use at \~5× lower
                     Crew Matching, Travel, Port)    cost than Opus.

  Edit-class model   Claude Haiku 4.5 (Notification) Fast and cheap for templated
                                                     notification work.

  Tool protocol      Model Context Protocol (MCP)    Each of the six mock tools is
                     --- Python SDK                  an MCP server; same contract
                                                     production tools will use.

  Agent toolset      Pre-built                       Orchestrator gets
                     \`agent_toolset_20260401\`      Read/Write/Bash for free for
                     (bash, file ops, web)           the plan artifact and audit
                                                     log.

  Language           Python 3.12                     Best support for Agent SDK,
                                                     MCP, and the data libraries
                                                     used inside the sandbox.

  API service        FastAPI + Uvicorn               Trigger endpoint, run
                                                     lifecycle, approval endpoint,
                                                     and run-state JSON read by the
                                                     approval page.

  Frontend (demo)    Single-page React app served as One approval page is the entire
                     static HTML (Tailwind via CDN)  custom UI. Live agent trace is
                                                     shown via Langfuse\'s own UI
                                                     --- no rebuild.

  State store        Postgres 16 + SQLAlchemy +      Runs, approvals, audit log,
                     asyncpg                         seed data, and pgvector
                                                     embeddings --- all in one
                                                     Postgres. Same engine as
                                                     production.

  Vector store       pgvector extension on the same  30 seeded port playbooks and
                     Postgres                        historic incidents indexed in a
                                                     \`documents\` table with a
                                                     \`vector(1536)\` column. One DB
                                                     to back up, one to reset.

  Procedural memory  memory/\*.md + Claude Skills    House compliance rules,
                                                     notification templates,
                                                     learnings. Versioned in git.

  HITL inbox         FastAPI route + single React    One approve / reject /
                     approval page + MailHog (SMTP   request-changes endpoint. Email
                     capture)                        contains a deep-link to the web
                                                     view.

  Observability      Langfuse (self-hosted via       Per-run trace with per-subagent
                     Docker) + OpenTelemetry         spans and per-tool spans; token
                                                     and cost roll-ups.

  Eval harness       Inspect AI                      30 scripted scenarios run from
                                                     CI on every commit to catch
                                                     quality regression.

  Secrets            1Password CLI for local; .env   Production will graduate to
                     files for the demo VM           Vault; explicitly out of scope
                                                     for the demo.

  Containerisation   Docker Compose (single host)    One file brings up the demo:
                                                     app, MCP servers, Postgres
                                                     (with pgvector), Langfuse.

  CI                 GitHub Actions                  Lint, type-check (mypy),
                                                     Inspect AI eval suite on PR.

  Deployment         Single VM (any cloud) + Docker  Production multi-region
                     Compose                         deferred; demo runs from one
                                                     box.
  ----------------------------------------------------------------------------------

## 4.2 Confirming the agent runtime choice

Two flavours of the Claude agent runtime exist. We use Managed Agents
for the demo and keep the Agent SDK for local iteration.

  ------------------------------------------------------------------------
  **Aspect**       **Claude Managed Agents**   **Claude Agent SDK**
  ---------------- --------------------------- ---------------------------
  Where it runs    Hosted by Anthropic         In our own process

  Sandbox          Managed (microVM per        We provide (Docker / local
                   session)                    FS)

  Session          Server-side, stateful by    We persist ourselves
  durability       design                      

  HITL pause       First-class; resumes        Possible but we build the
  survival         cleanly after pauses        WAL

  Best fit         Live demo + production      Local prompt iteration +
                                               unit tests

  Cost model       Per-token + per-session     Per-token only
                   compute                     
  ------------------------------------------------------------------------

> *Practical rule: engineers run the Agent SDK locally for fast prompt
> iteration. CI and the live demo use Managed Agents. The prompts and
> subagent definitions are identical between the two.*

## 4.3 Python dependencies

Pinned in \`pyproject.toml\`. Tight set; nothing exotic.

- **claude-agent-sdk** --- local agent loop and subagent harness.

- **anthropic** --- Managed Agents API client; sets the
  \`managed-agents-2026-04-01\` beta header automatically.

- **mcp** --- official MCP Python SDK for the six tool servers.

- **fastapi + uvicorn** --- API for triggers, approval, and run-state
  JSON.

- **sqlalchemy + asyncpg** --- async access to the Postgres state store.

- **pgvector** --- Python helper that registers the pgvector type with
  SQLAlchemy and exposes similarity-search operators.

- **alembic** --- schema migrations; one initial migration creates the
  tables and enables the \`vector\` extension.

- **pydantic** --- typed tool I/O schemas.

- **httpx** --- outbound calls from MCP servers (HTTP integrations).

- **aiosmtplib + email-validator** --- async SMTP send to MailHog;
  recipient validation to catch hallucinated addresses.

- **opentelemetry-sdk + langfuse** --- tracing.

- **inspect-ai** --- eval suite.

- **pytest + pytest-asyncio + ruff + mypy** --- dev tooling.

# 5. Architecture

The architecture follows the standard pattern of a planner agent on top,
a tier of specialist agents in the middle, and a tool layer underneath.
State, memory, HITL, and observability sit alongside as cross-cutting
services.

![architecture
diagram](media/image1.png "diagram"){width="6.458333333333333in"
height="4.614583333333333in"}

*Figure 1 --- Demo architecture: triggers → orchestrator → specialist
agents → mocked MCP tool layer → state, memory, HITL, observability.*

## 5.1 Layers

### Trigger layer

Three trigger sources drive a crew-change run. In the demo, all three
are exposed as a single POST /trigger endpoint, with the body
distinguishing the type. A simple cron job seeded with three demo
vessels emits a contract-ending trigger for the live walkthrough; an
operator can also fire an emergency-replacement trigger by curl-ing the
endpoint during the demo.

- **Contract nearing completion:** scheduled job scans the seeded crew
  roster nightly and emits triggers when a contract end-date is within
  the configured window (default 30 days).

- **New voyage schedule:** voyage record created in the seed DB →
  trigger emitted with the voyage\'s first port and ETA.

- **Emergency crew replacement:** operator-initiated trigger via \`curl
  POST /trigger\`; carries vessel id, rank, and target port.

### Master Orchestrator

A single Claude agent (Opus 4.7) that owns the run end-to-end. It
receives the trigger, drafts a plan, delegates work to specialists,
monitors completion, handles exceptions, and assembles the final plan
artifact. The orchestrator never touches operational tools directly in
the demo --- its job is delegation and synthesis.

- Reads memory at run start: vessel history, prior assignments on this
  vessel, house compliance and notification rules.

- Spawns specialists as subagents, in parallel where dependencies allow.

- Pauses for the human approval gate before any dispatch-class side
  effect.

- Writes the audit log entry and the learnings entry at the end of each
  run.

### Specialist agents (five subagents)

Each specialist is a Claude subagent with an isolated context, a focused
system prompt, and a narrow set of tools. The orchestrator passes in a
typed task brief and receives a typed result digest --- not the full
transcript.

  ----------------------------------------------------------------------------
  **Agent**      **Model**   **Primary tools**       **Returns**
  -------------- ----------- ----------------------- -------------------------
  Compliance     Sonnet 4.6  cert_registry, crew_db, validity report per
                             visa_rules              check + missing-doc list

  Crew Matching  Sonnet 4.6  crew_db                 ranked candidate list
                                                     with rationale

  Travel         Sonnet 4.6  flight_api (mock),      itinerary + transit-visa
  Coordination               visa_rules              notes + rebooking plan

  Port &         Sonnet 4.6  port_rules              port-specific dos &
  Immigration                                        don\'ts + required docs

  Notification & Haiku 4.5   notify (mock email)     list of messages
  Esc.                                               dispatched + SLA timers
                                                     set
  ----------------------------------------------------------------------------

> *Personality matters. Compliance is paranoid and refuses ambiguity.
> Crew Matching ranks transparently and shows its work. Travel is
> opportunistic and learns from rebooking. Port is rules-bound and
> conservative. Notification is terse and prompt. These voices show up
> in the demo trace and make the multi-agent value visible to the
> reviewer.*

### Tool layer

Six MCP servers, all mocked for the demo, written in Python and run as
sidecars next to the agent harness. Each server is deterministic and
seeded so the demo is reproducible. Each tool implements a small
idempotency-key check so retries are safe.

  -----------------------------------------------------------------------
  **MCP server**     **Demo behaviour**
  ------------------ ----------------------------------------------------
  crew_db            Reads a seeded Postgres table of 60 mariners with
                     rank, nationality, DP experience, certifications,
                     availability, and last-assignment date.

  cert_registry      Returns STCW, medical, and vaccination validity for
                     a given mariner; can be told to return \'expired\'
                     for one mariner to force the chasing flow.

  visa_rules         Returns visa requirements between any two countries;
                     can be told to return \'transit visa required\' to
                     force a Travel rework.

  flight_api         Returns synthetic flight options between any two
                     airports; supports an injected \'cancellation\'
                     event to demonstrate rebooking.

  port_rules         Returns embarkation rules for a small set of demo
                     ports (Singapore, Rotterdam, Houston, Fujairah).

  notify             Sends emails via MailHog (SMTP capture sink running
                     on the demo VM) and writes to the audit log; emails
                     are visible in the MailHog web UI, no mail leaves
                     the VM.
  -----------------------------------------------------------------------

### State, memory, HITL, observability

- **Session WAL + checkpoint:** Managed Agents handles durable session
  state. We additionally write each run\'s milestones to a Postgres runs
  table for replay and inspection.

- **Episodic memory:** past crew-change plans, keyed by vessel id and
  date, queryable by the orchestrator at run start.

- **Semantic memory:** a \`documents\` table in the same Postgres with a
  \`vector(1536)\` column (pgvector), seeded with port playbooks,
  charterer briefs, and historic incident write-ups. Read by Port &
  Immigration and Compliance agents via cosine-similarity search.

- **Procedural memory:** Skills + a memory directory (memory/\*.md)
  capturing house compliance rules, notification templates, and lessons
  (e.g. \'visa lead-time for Filipino mariners into Singapore: 5--7
  working days\').

- **HITL gate:** a pre-tool hook intercepts the dispatch-class tool
  calls (final notify, audit-log commit) and parks the run in a
  \'pending approval\' state. A demo web inbox lets the reviewer approve
  or reject; the run then resumes.

- **Observability:** OpenTelemetry → Langfuse, plus the Managed Agents
  native trace view. The demo readout uses Langfuse to walk the audience
  through each subagent span and tool call.

# 6. Demo scenario

The live walkthrough drives a single trigger end-to-end. The scenario is
designed to exercise every layer in the architecture in under 15 minutes
--- including a deliberate document-chasing branch and a deliberate
flight cancellation --- and to end on a human approval gate that the
reviewer themselves can act on.

> *Scenario: MV Nordic Aurora, a chemical tanker currently at sea, has
> its Chief Engineer\'s contract ending in 12 days. Relief required at
> Singapore. Vessel arrives Singapore on day 11. Demo target:
> orchestrator produces an approved crew-change plan, including flight,
> visa transit, port docs, and master notification.*

![architecture diagram](media/image2.png "diagram"){width="6.875in"
height="4.177083333333333in"}

*Figure 2 --- Demo scenario swim-lane: trigger to dispatch in six
phases, with one HITL pause and one injected failure to demonstrate
recovery.*

## 6.1 Phase-by-phase

### Phase 1 --- Plan

Orchestrator receives the trigger. It reads vessel history and prior
plans for MV Nordic Aurora from episodic memory, reads the house
compliance and notification rules from procedural memory, and drafts a
five-step plan: validate current Chief Engineer\'s offboarding
readiness, identify relief candidates, validate the chosen candidate\'s
documents, arrange travel and port docs, notify all parties. The plan is
written to the run record before any tool fires.

### Phase 2 --- Check (Compliance Agent)

Orchestrator delegates to Compliance with the current Chief Engineer\'s
mariner id and a target offboarding date. Compliance queries
cert_registry and visa_rules and returns \'all green except medical due
in 4 days\'. In the demo, we seed one of the shortlisted relief
candidates with an expired STCW certificate; Compliance flags it,
autonomously sends a document-request notification via the notify tool,
and continues evaluating the rest of the shortlist.

> *This branch is critical for the demo --- it shows the agent doing
> what the human would have spent two hours on, and shows the agent
> autonomously deciding to chase rather than escalate.*

### Phase 3 --- Match (Crew Matching Agent)

Orchestrator delegates to Crew Matching with the rank (Chief Engineer),
vessel type (chemical tanker), and required DP class. Crew Matching
pulls candidates from crew_db, filters by rank and availability, ranks
by fatigue (time since last assignment), DP experience, and nationality
fit for the next planned voyage. It returns a top-three with rationale.
Orchestrator picks the top candidate and confirms availability.

### Phase 4 --- Travel + Port (parallel)

Orchestrator fans out two subagents in parallel. Travel queries
flight_api for routes from the candidate\'s home (Manila) to Singapore,
validates transit visa requirements through visa_rules, and proposes an
itinerary. Port queries port_rules for Singapore\'s current embarkation
requirements (e.g. yellow-fever certificate, valid seaman\'s book) and
returns the document checklist. In parallel, Notification kicks off a
briefing email to the vessel master via the notify tool.

> *Injected failure: midway through Phase 4, the flight_api tool returns
> a cancellation for the chosen flight. The Travel agent detects this on
> its second poll, picks an alternative itinerary, validates the new
> transit-visa implications, and reports the change back to the
> orchestrator without human intervention. This demonstrates the
> long-running rebooking behaviour required by the use case.*

### Phase 5 --- Approve (HITL gate)

Orchestrator assembles the final plan: candidate, certifications report,
itinerary, port docs, notifications dispatched. It calls publish_plan,
which is gated by a pre-tool hook. The run state is durably parked. An
approval-request email lands in the MailHog inbox with a deep-link to
the web view; the crewing manager reviewer opens the link and can
approve, reject, or request changes. On approve, the run resumes from
the checkpoint.

### Phase 6 --- Dispatch

On approval, the orchestrator commits the plan to the audit log,
broadcasts the final confirmation through the Notification agent, and
writes a learnings entry to procedural memory (e.g. \'visa transit
Singapore for Filipino Chief Engineer: 5 working days minimum, confirmed
twice this month\'). Run ends. The Langfuse trace UI shows the complete
run end-to-end.

# 7. Agent specifications

Each agent has a focused system prompt, a narrow tool allowlist, and a
typed result schema. These specifications are what the demo team builds
against.

## 7.1 Master Orchestrator

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Opus 4.7

  Tools         spawn_subagent, read_memory, write_memory, publish_plan
                (HITL-gated), write_audit

  Inputs        trigger payload (type, vessel id, rank or context, target
                port, target date)

  Outputs       plan artifact (JSON), audit log entry, learnings entry

  Budgets       20 steps, \$2.00, 10 minutes wall-clock

  Personality   Plans before acting. Names risks up-front. Delegates
                aggressively. Escalates only when a specialist cannot
                resolve autonomously.
  ------------------------------------------------------------------------

## 7.2 Compliance Agent

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Sonnet 4.6

  Tools         cert_registry, crew_db, visa_rules, notify (chase only)

  Inputs        mariner id (or list), target embark date, target port

  Outputs       per-check status, missing-doc list, autonomous chase
                actions taken

  Budgets       8 steps, \$0.40 per invocation

  Personality   Paranoid. Refuses ambiguity. Distinguishes hard blockers
                from soft warnings.
  ------------------------------------------------------------------------

## 7.3 Crew Matching Agent

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Sonnet 4.6

  Tools         crew_db

  Inputs        rank, vessel type, DP requirement, voyage context, target
                date

  Outputs       ranked candidates (top 3) with score breakdown and
                rationale

  Budgets       6 steps, \$0.30 per invocation

  Personality   Transparent. Shows the ranking math. Surfaces ties and
                lets the orchestrator decide.
  ------------------------------------------------------------------------

## 7.4 Travel Coordination Agent

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Sonnet 4.6

  Tools         flight_api (mock), visa_rules

  Inputs        candidate id, origin city, target port, embark date window

  Outputs       itinerary, transit-visa notes, rebooking decisions if any

  Budgets       10 steps, \$0.50 per invocation; long-running monitor mode
                allowed

  Personality   Opportunistic. Tries the cheapest viable option first.
                Re-plans when disrupted.
  ------------------------------------------------------------------------

## 7.5 Port & Immigration Agent

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Sonnet 4.6

  Tools         port_rules

  Inputs        target port, embark date, nationality

  Outputs       embarkation rules, required documents, local restrictions

  Budgets       5 steps, \$0.20 per invocation

  Personality   Rules-bound. Conservative. Cites the rule source.
  ------------------------------------------------------------------------

## 7.6 Notification & Escalation Agent

  ------------------------------------------------------------------------
  **Field**     **Value**
  ------------- ----------------------------------------------------------
  Model         Claude Haiku 4.5

  Tools         notify (mock)

  Inputs        audience (master, ops, agent), message template id,
                payload

  Outputs       dispatched messages, SLA timers set, escalations queued

  Budgets       5 steps, \$0.05 per invocation

  Personality   Terse. Punctual. Re-sends with escalation suffix when SLA
                breaches.
  ------------------------------------------------------------------------

# 8. State, memory, and human-in-the-loop

## 8.1 Memory model

All five memory tiers are exercised in the demo, even though the data
backing each tier is deliberately small.

  -------------------------------------------------------------------------
  **Tier**     **What it is in this demo**            **Where it lives**
  ------------ -------------------------------------- ---------------------
  Working      Active context the                     Model context,
               orchestrator/specialist agents see     managed by the SDK

  Short-term   Current run scratchpad ---             Managed Agents
               plan-in-progress, intermediate results session + Postgres

  Episodic     Past crew-change runs for the same     Postgres \`runs\`
               vessel, with outcomes                  table

  Semantic     Port playbooks, charterer briefs,      Postgres
               historic incidents                     \`documents\` table
                                                      with pgvector (seeded
                                                      with \~30 docs)

  Procedural   House compliance rules, notification   memory/\*.md files +
               templates, learnings                   Skills
  -------------------------------------------------------------------------

## 8.2 State and crash recovery

The hosted Managed Agents harness persists session state across the
agent loop; our demo adds a Postgres runs table holding milestone events
(plan drafted, subagent dispatched, subagent returned, awaiting
approval, approved, dispatched). The combination lets us resume a run
after the worker is killed mid-flight (we will demonstrate this with a
deliberate kill during Phase 3 in the demo).

- Each side-effecting tool call carries an idempotency key derived from
  run id + step id, so a replayed tool call is a no-op.

- HITL pauses can last hours in the demo. The run record holds enough to
  rehydrate the orchestrator\'s context on resume.

- If a subagent crashes, the orchestrator\'s on-error hook classifies
  (transient vs. terminal) and either retries with backoff or escalates
  to the audit log with an exception entry.

## 8.3 HITL approval gate

Exactly one gate in the demo, at publish_plan. The pattern is reusable
for any other dispatch-class action.

1.  Orchestrator calls publish_plan with the assembled plan artifact.

2.  pre-tool hook intercepts, writes the plan + run id to the approval
    inbox, and pauses the run.

3.  Approval-request email lands in MailHog; reviewer opens the
    deep-link, sees the web inbox, and clicks Approve / Reject / Request
    changes.

4.  Inbox writes the decision to the approvals table and signals the
    parked run to resume.

5.  Orchestrator continues from the checkpoint, branching on the
    reviewer\'s decision.

# 9. Implementation plan

Target: a working demo built in a single focused day. The plan below
describes the repo layout, environment setup, per-component
implementation notes, and a \'done\' checklist used as the gate before
the live walkthrough.

> *One-day build is achievable because the heavy lifting --- agent loop,
> sandbox, session durability, tool execution --- is handled by Claude
> Managed Agents. The team\'s work is configuration: prompts, six small
> mock MCP servers, a thin FastAPI shell, and a minimal UI.*

## 9.1 Repository layout

Monorepo, single Python package, single Docker Compose file. The custom
frontend is one HTML file with React loaded via CDN --- no separate
build pipeline.

> crew-change-orchestrator/
>
> ├── pyproject.toml \# pinned deps; see §4.3
>
> ├── docker-compose.yml \# Postgres (pgvector) + MailHog + Langfuse + 6
> MCP servers
>
> ├── .env.example \# ANTHROPIC_API_KEY, SMTP_HOST, FROM_ADDRESS, \...
>
> ├── README.md \# 5-minute local start
>
> │
>
> ├── app/
>
> │ ├── api/ \# FastAPI routes: /trigger, /runs, /approve
>
> │ ├── orchestrator/ \# Master Orchestrator agent definition
>
> │ ├── specialists/ \# 5 subagent definitions (one .py each)
>
> │ ├── hooks/ \# pre_tool_approval, on_error_retry
>
> │ ├── memory/ \# Postgres + pgvector adapters; procedural md loaders
>
> │ ├── runs/ \# run state machine + WAL milestones
>
> │ └── telemetry/ \# OTel + Langfuse setup
>
> │
>
> ├── mcp_servers/ \# one folder per tool --- runs as a sidecar
>
> │ ├── crew_db/
>
> │ ├── cert_registry/
>
> │ ├── visa_rules/
>
> │ ├── flight_api/ \# mock; supports injected cancellation
>
> │ ├── port_rules/
>
> │ └── notify/ \# mock email via MailHog (SMTP)
>
> │
>
> ├── memory/ \# procedural memory (committed to git)
>
> │ ├── house_compliance.md
>
> │ ├── notification_templates.md
>
> │ └── learnings.md \# appended by the orchestrator at run end
>
> │
>
> ├── skills/ \# Claude Skills loaded by Managed Agents
>
> │ ├── compliance/SKILL.md
>
> │ ├── crew_matching/SKILL.md
>
> │ └── port_brief/SKILL.md
>
> │
>
> ├── seed/ \# demo data: 3 vessels, 60 mariners, 30 docs
>
> ├── alembic/ \# schema migrations (one initial revision)
>
> ├── evals/ \# Inspect AI eval scenarios
>
> ├── frontend/ \# single approve.html (React + Tailwind via CDN)
>
> └── tests/ \# pytest + recorded trace fixtures

## 9.2 Environment setup

Local dev brings up the full stack with one command after the .env is
filled in.

> \# 1. prerequisites
>
> \# Python 3.12, uv (pip-replacement), Docker Desktop, Node 20
>
> \# 2. clone + install
>
> git clone \<repo\> && cd crew-change-orchestrator
>
> uv sync \# installs pinned deps from pyproject.toml
>
> cp .env.example .env \# fill in ANTHROPIC_API_KEY, DATABASE_URL,
> SMTP_HOST, FROM_ADDRESS
>
> \# 3. bring up sidecars (Postgres + pgvector, MCP servers, MailHog,
> Langfuse)
>
> docker compose up -d
>
> \# 4. run schema migrations (creates tables + enables \`vector\`
> extension)
>
> uv run alembic upgrade head
>
> \# 5. seed the demo data
>
> uv run python -m seed.load \# 3 vessels + 60 mariners + 30 docs
> (embedded)
>
> \# 6. run the app
>
> uv run uvicorn app.api.main:app \--reload \--port 8000
>
> \# 7. fire a demo trigger
>
> curl -X POST localhost:8000/trigger \\
>
> -H \"content-type: application/json\" \\
>
> -d \'{\"type\":\"emergency\",\"vessel_id\":\"V001\",\"rank\":\"Chief
> Engineer\",\"port\":\"SGSIN\"}\'

## 9.3 Component-by-component implementation notes

### 9.3.1 Defining the agent in Managed Agents

The orchestrator is created once and referenced by id from every
session. Skills, MCP servers, and the pre-built toolset are wired in
here.

> \# scripts/create_agent.py
>
> from anthropic import Anthropic
>
> client = Anthropic() \# beta header set automatically for
> managed-agents-2026-04-01
>
> agent = client.beta.agents.create(
>
> name=\"crew-change-orchestrator\",
>
> model={\"id\": \"claude-opus-4-7\"},
>
> system=open(\"app/orchestrator/system_prompt.md\").read(),
>
> tools=\[
>
> {\"type\": \"agent_toolset_20260401\"}, \# bash, read, write, web,
> etc.
>
> {\"type\": \"mcp\", \"server\": \"crew_db\"},
>
> {\"type\": \"mcp\", \"server\": \"cert_registry\"},
>
> {\"type\": \"mcp\", \"server\": \"visa_rules\"},
>
> {\"type\": \"mcp\", \"server\": \"flight_api\"},
>
> {\"type\": \"mcp\", \"server\": \"port_rules\"},
>
> {\"type\": \"mcp\", \"server\": \"notify\"},
>
> \],
>
> skills=\[\"compliance\", \"crew_matching\", \"port_brief\"\],
>
> )
>
> print(agent.id) \# → save into .env as AGENT_ID

### 9.3.2 Trigger endpoint and run lifecycle

A single FastAPI route turns a trigger into a Managed Agents session.
The run id and session id are persisted to Postgres before the agent is
dispatched, so a crash before the first agent step still leaves a
recoverable record.

> \# app/api/main.py (abridged)
>
> \@router.post(\'/trigger\')
>
> async def trigger(req: TriggerRequest, db: AsyncSession =
> Depends(get_db)):
>
> run = await create_run(db, req) \# status=\'created\'
>
> session = await client.beta.agents.sessions.create(
>
> agent_id=settings.AGENT_ID,
>
> environment_id=settings.ENV_ID,
>
> metadata={\'run_id\': run.id},
>
> )
>
> await update_run(db, run.id, session_id=session.id,
> status=\'running\')
>
> await client.beta.agents.sessions.messages.create(
>
> session_id=session.id,
>
> content=render_initial_brief(req), \# the run kickoff prompt
>
> )
>
> return {\'run_id\': run.id, \'session_id\': session.id}

### 9.3.3 MCP servers (mock pattern)

All six MCP servers follow the same shape. Deterministic, seeded, and
capable of returning an injected failure for the demo branches.

> \# mcp_servers/flight_api/server.py (abridged)
>
> from mcp.server.fastmcp import FastMCP
>
> from .seed import flights, INJECTED_CANCELLATIONS
>
> mcp = FastMCP(\"flight_api\")
>
> \@mcp.tool()
>
> async def search_flights(origin: str, dest: str, date: str) -\>
> list\[Flight\]:
>
> return \[f for f in flights if f.origin == origin and f.dest == dest
>
> and f.date == date and f.id not in INJECTED_CANCELLATIONS\]
>
> \@mcp.tool()
>
> async def watch_status(flight_id: str) -\> FlightStatus:
>
> if flight_id in INJECTED_CANCELLATIONS:
>
> return FlightStatus(state=\"cancelled\", reason=\"injected for demo\")
>
> return FlightStatus(state=\"on_time\")
>
> if \_\_name\_\_ == \"\_\_main\_\_\":
>
> mcp.run(transport=\"stdio\")

### 9.3.4 Specialist subagent definition

Each specialist is a subagent with a narrow tool allowlist and a typed
result. The orchestrator spawns specialists via the SDK\'s subagent
primitive; results return as a typed digest, not the full transcript.

> \# app/specialists/compliance.py
>
> from claude_agent_sdk import SubagentDefinition
>
> compliance_agent = SubagentDefinition(
>
> name=\"compliance\",
>
> model=\"claude-sonnet-4-6\",
>
> system=open(\"app/specialists/prompts/compliance.md\").read(),
>
> allowed_tools=\[\"cert_registry\_\_check\", \"crew_db\_\_lookup\",
>
> \"visa_rules\_\_check\", \"notify\_\_send\"\],
>
> result_schema=ComplianceReport, \# pydantic model
>
> budget={\"steps\": 8, \"usd\": 0.40},
>
> )

### 9.3.5 HITL gate via a pre-tool hook

The pre-tool hook intercepts publish_plan, writes a row into the
approvals table, sends an approval-request email with a deep link to the
web view, and pauses the run. The hosted Managed Agents session is
parked until the approval endpoint signals it to resume.

> \# app/hooks/pre_tool_approval.py
>
> \@hook(event=\"pre_tool\", tool=\"publish_plan\")
>
> async def gate_publish(ctx: HookContext, args: PublishArgs):
>
> approval = await approvals.create(
>
> run_id=ctx.metadata\[\'run_id\'\],
>
> artifact=args.plan, status=\"pending\",
>
> )
>
> await mail.send(
>
> to=settings.APPROVER_EMAIL,
>
> subject=f\"\[CCO-{ctx.metadata\[\'run_id\'\]}\] Crew-change plan
> pending review\",
>
> body=f\"Plan ready for review:
> {settings.UI_URL}/approve/{approval.id}\",
>
> )
>
> return HookResult.pause(reason=\"awaiting_approval\")
>
> \# Approval endpoint resumes the parked session (reviewer clicks
> button on web page)
>
> \@router.post(\'/approve/{approval_id}\')
>
> async def approve(approval_id: str, decision: Decision):
>
> await approvals.set(approval_id, decision)
>
> await client.beta.agents.sessions.resume(
>
> session_id=approval.run.session_id,
>
> input=decision.model_dump(),
>
> )

## 9.4 \'Done\' checklist per workstream

Each workstream is gated by the items below. The walkthrough cannot
proceed until every box is green.

### Scaffolding

- \`docker compose up\` brings up app + 6 MCP servers + Postgres
  (pgvector) + MailHog + Langfuse without errors.

- \`curl /health\` returns 200 from the FastAPI app.

- A no-op agent run is visible in Langfuse with a trace id.

### MCP servers

- Each server registers its tools and responds to a manual MCP call from
  the SDK.

- Seed data loads idempotently --- running \`seed.load\` twice does not
  duplicate.

- flight_api accepts an env flag to inject a cancellation on a named
  flight id.

### Orchestrator + specialists

- Run kickoff: orchestrator reads procedural memory and writes a plan to
  the run record before spawning any subagent.

- Each subagent returns a pydantic-validated result; orchestrator
  rejects malformed results.

- Subagent budgets enforced --- exceeded budget surfaces as a typed
  exception, not a silent failure.

### Memory

- Episodic: orchestrator\'s first message in a new run includes a digest
  of prior runs on the same vessel.

- Semantic: pgvector returns the right port playbook for at least three
  of the four demo ports.

- Procedural: a learnings entry is appended to memory/learnings.md at
  run end and is visible in git.

### HITL gate

- publish_plan invocation pauses the session; the trace in Langfuse
  shows the pause event.

- Approval inbox shows the parked plan with a clear approve / reject /
  changes affordance.

- Approve resumes the session and completes the run; reject ends the run
  with a clean audit entry.

### Crash recovery

- Killing the FastAPI worker mid-run does not lose progress; restarting
  the worker resumes the session.

- No side-effecting tool is called twice on resume (verified by
  idempotency-key check).

### Demo UI + observability

- Approval page renders the plan artifact and the three decision
  buttons; POSTing a decision resumes the parked run.

- Langfuse trace UI shows the live run --- orchestrator span, each
  subagent span, every tool call, token + cost roll-up --- without any
  custom code.

- Audit log viewer (a \`/runs/{id}\` JSON endpoint, optionally rendered
  as a table) surfaces tool calls + arguments + approver decision.

- Demo script flows from trigger → Langfuse trace → email → approval
  page → publish in under 15 minutes.

# 10. Acceptance criteria

## 10.1 Demo gates (must show live)

- End-to-end run on the seeded MV Nordic Aurora scenario completes in
  under 15 minutes wall-clock, all six agents visible in the trace.

- Compliance autonomously detects the seeded expired STCW certificate,
  chases via notify, and proceeds with the next candidate.

- Travel autonomously rebooks after the injected flight cancellation,
  with no human prompt in between.

- HITL pause halts the run; reviewer approves from the demo inbox; run
  resumes and publishes.

- Worker-kill test during Phase 3 results in a resumed run with no
  duplicate side effects.

- Final plan artifact includes candidate, certifications report,
  itinerary, transit-visa note, port docs checklist, notifications log,
  and audit-log id.

## 10.2 Numerical gates

  -----------------------------------------------------------------------
  **Metric**                                **Target**
  ----------------------------------------- -----------------------------
  Median wall-clock per run (no HITL pause) ≤ 8 minutes

  Cost per run (median)                     ≤ \$2.50

  Crash-resume success                      5/5 worker kills resume
                                            cleanly

  HITL durability                           Pause + resume after 24h: 0%
                                            data loss

  Audit log completeness                    Every tool call captured with
                                            idempotency key + timestamp
  -----------------------------------------------------------------------

## 10.3 Explicitly out of scope for the demo

- Live integrations with real crew, certificate, flight, or notification
  systems --- all mocked.

- Multi-tenancy. Single tenant, single fleet, single reviewer for the
  demo.

- Regional data residency, PII handling certification, or any compliance
  audit beyond the agent\'s own functional compliance checks.

- High availability. Single region, single worker pool, no failover.

- Production-grade UI. The demo has one approval page; the trace view is
  Langfuse\'s stock UI; everything else is curl + JSON.

- Long-horizon learning loops beyond a single learnings memory write at
  run end.

# 11. Risks and mitigations

  -----------------------------------------------------------------------
  **Risk**                          **Mitigation in the demo**
  --------------------------------- -------------------------------------
  Orchestrator over-delegates, runs Bake a deliberate compliance branch
  end-to-end without exercising     and a deliberate cancellation branch
  memory or recovery.               into the seeded scenario.

  Agent voice collapses --- all     Distinct system prompts per role with
  five specialists sound the same.  named personality; spot-check on
                                    dry-runs; tune until visible in
                                    trace.

  Live demo breaks because a model  Pre-recorded fallback video. Step +
  call slows down or a tool flakes. cost budgets to prevent runaway.
                                    Cache the seed data.

  Reviewer cannot tell what the     Langfuse trace, per-subagent spans,
  agents actually did.              and a one-page run summary
                                    auto-generated at the end of each
                                    run.

  Stakeholders assume the demo is   This document. The \'out of scope\'
  production-ready.                 section is read out at the demo open.

  The mocked tools hide real-world  Capture integration risks in the
  integration risk.                 next-steps backlog explicitly per
                                    tool, with named system owners.
  -----------------------------------------------------------------------

# 12. Next steps after the demo

If the demo lands and the decision is to invest, the natural next 4--6
weeks of work split into three workstreams.

### Workstream 1 --- Real integrations

- Replace mock crew_db with a thin adapter over the real crewing system
  (read-only first).

- Replace mock cert_registry with the flag-state document service.

- Replace mock flight_api with a travel-desk integration (likely
  human-in-the-loop initially).

- Replace mock notify (MailHog) with a production email service (e.g.
  AWS SES, Postmark, or the corporate Exchange relay).

### Workstream 2 --- Production hardening

- Multi-tenancy and per-tenant data isolation.

- Regional deployment + data residency review with Anthropic.

- Real audit log with append-only storage and tamper-evident hashes.

- SLA + on-call runbook; alerting on budget breaches and failed runs.

### Workstream 3 --- Quality and trust

- Eval suite of 30+ realistic scenarios (Inspect AI) with regression
  gates.

- Prompt-injection adversarial tests on tool outputs.

- Reviewer feedback loop captured into procedural memory automatically.

- Per-fleet personalisation of compliance and notification rules.

# Appendix A --- Orchestrator system prompt (sketch)

This sketch shows the shape; the real prompt is iterated during build.

> **You are the Master Orchestrator for a maritime crew-change run.**
>
> Your job is to produce an approved crew-change plan for a single
> trigger event, by delegating to five specialist subagents and
> assembling their output.
>
> **Rules of engagement:**
>
> 1\. Always read vessel history and house rules from memory before
> planning.
>
> 2\. Draft a written plan before any subagent is spawned. Update the
> plan as you learn.
>
> 3\. Spawn Compliance and Crew Matching first, in that order if there
> is a named candidate, in parallel if not.
>
> 4\. Spawn Travel, Port, and Notification in parallel once a candidate
> is chosen.
>
> 5\. Never call publish_plan directly --- it is gated. Assemble the
> plan, then call publish_plan; the human reviewer will approve, reject,
> or request changes.
>
> 6\. On any unrecoverable specialist failure, escalate to the audit log
> with a clear exception entry and stop.
>
> 7\. At the end of every run, write one short learnings entry to
> procedural memory.
>
> **You are paranoid about safety: no real-world side effect happens
> without the reviewer\'s approval.**

# Appendix B --- Plan artifact schema

The JSON artifact returned at the end of every run. Both the approval
page and the audit log read this shape.

> {
>
> \"run_id\": string,
>
> \"trigger\": { \"type\": \"contract_ending\" \| \"new_voyage\" \|
> \"emergency\", \... },
>
> \"vessel\": { \"id\": string, \"name\": string, \"type\": string,
> \"flag\": string },
>
> \"rank\": string,
>
> \"embark\": { \"port\": string, \"date\": ISO8601 },
>
> \"candidate\": { \"mariner_id\": string, \"rationale\": string,
> \"rank_score\": number },
>
> \"compliance\": { \"checks\": \[\...\], \"blockers\": \[\...\],
> \"warnings\": \[\...\] },
>
> \"itinerary\": { \"legs\": \[\...\], \"transit_visas\": \[\...\] },
>
> \"port_docs\": { \"required\": \[\...\], \"warnings\": \[\...\] },
>
> \"notifications\": { \"sent\": \[\...\], \"sla_timers\": \[\...\] },
>
> \"approval\": { \"decision\": \"approve\"\|\"reject\"\|\"changes\",
> \"by\": string, \"at\": ISO8601, \"note\": string },
>
> \"audit_log_id\": string,
>
> \"cost_usd\": number,
>
> \"wall_clock_sec\": number
>
> }

# Appendix C --- Glossary

  -----------------------------------------------------------------------
  **Term**         **Meaning in this document**
  ---------------- ------------------------------------------------------
  STCW             Standards of Training, Certification and Watchkeeping
                   --- the IMO convention governing seafarer
                   certification.

  DP               Dynamic Positioning --- a vessel\'s ability to
                   maintain position automatically; certain ranks require
                   DP certificates.

  Crew change      The act of swapping crew on a vessel, typically at a
                   port call.

  Relief crew      Mariners coming on board to replace those signing off.

  Flag state       The state under whose laws the vessel is registered;
                   sets some compliance requirements.

  Charterer        The party hiring the vessel; may impose additional
                   crewing requirements.

  HITL             Human-in-the-loop --- a pause in the agent run for a
                   human approval or correction.

  MCP              Model Context Protocol --- the open protocol used to
                   expose tools to agents.

  Managed Agents   Anthropic\'s hosted agent harness; handles sandbox,
                   session durability, and tool execution.

  Subagent         An agent spawned by a parent agent with its own
                   isolated context window.

  Audit log        Append-only record of agent decisions, tool calls, and
                   human approvals for traceability.
  -----------------------------------------------------------------------

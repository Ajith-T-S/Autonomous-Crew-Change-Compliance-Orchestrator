# Crew Change & Compliance Orchestrator

Demo-grade multi-agent prototype on Claude Managed Agents.
Full design: see docs/design.md. Read it before making non-trivial changes.

## Stack
- Python 3.12, FastAPI, async throughout
- Postgres 16 + pgvector (SQLAlchemy + asyncpg)
- Claude Managed Agents (beta header: managed-agents-2026-04-01)
- Agent SDK for local iteration
- MCP for tool servers — six mocked: crew_db, cert_registry, visa_rules,
  flight_api, port_rules, notify
- MailHog for outbound email capture (SMTP on 1025, UI on 8025)
- Langfuse for tracing
- Docker Compose for sidecars; uv for Python deps; alembic for migrations

## Models
- Orchestrator: claude-opus-4-7
- Specialists: claude-sonnet-4-6
- Notification: claude-haiku-4-5

## Conventions
- pydantic for every tool I/O schema
- alembic migrations for every schema change
- idempotency keys on every side-effecting tool
- run_id propagated through every log line, span, and audit-log row

## What we are NOT building
- Real upstream integrations — all six tools are mocked
- Auth, multi-tenancy, multi-region
- Production UI — one approval page (single HTML file with React via CDN)
  plus Langfuse traces

## When implementing
- The code snippets in docs/design.md §9.3 are illustrative. Always verify the
  actual SDK shapes against the official docs:
  https://docs.claude.com/en/api/managed-agents
  https://docs.claude.com/en/agent-sdk
- After each component lands, run it end-to-end. Don't trust "it should work."
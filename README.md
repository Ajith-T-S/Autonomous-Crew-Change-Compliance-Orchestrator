# Crew Change & Compliance Orchestrator

Demo-grade multi-agent prototype on **Claude Managed Agents** for maritime
crew-change coordination. One trigger event, five specialist subagents, one
human approval gate, end-to-end plan in under 15 minutes.

Full design: [`docs/design.md`](docs/design.md). Read it before non-trivial
changes.

---

## 5-minute local start (Windows)

### Prerequisites

- **Python 3.12** — `python --version`
- **uv** — `pip install uv` (or `winget install astral-sh.uv`)
- **Docker Desktop** — running, with WSL2 backend
- **PowerShell 5.1+** — comes with Windows

### Bring it up

```powershell
# 1. Install pinned deps
uv sync

# 2. Configure env
Copy-Item .env.example .env
# then edit .env and set ANTHROPIC_API_KEY

# 3. Bring up sidecars (Postgres + pgvector, MailHog)
.\make.ps1 up

# 4. Run schema migrations (creates tables + enables `vector` extension)
.\make.ps1 migrate

# 5. Load demo data (8 mariners, 21 certs, 12 visa rules, 10 flights, 13 port rules)
.\make.ps1 seed

# 6. Run the FastAPI app (auto-reload, port 8000)
.\make.ps1 app
```

### Verify

```powershell
# Postgres up + pgvector loaded
docker exec -it cco-postgres psql -U demo -d cco -c "SELECT extname FROM pg_extension WHERE extname = 'vector';"

# All eleven tables present
docker exec -it cco-postgres psql -U demo -d cco -c "\dt"

# MailHog UI
Start-Process http://localhost:8025
```

### Reset everything

```powershell
# Wipes the Postgres volume, brings sidecars back up, re-migrates, re-seeds.
.\make.ps1 reset
```

---

## Repo layout (current scaffolding)

```
.
├── pyproject.toml          # pinned deps (uv-managed); see docs/design.md §4.3
├── docker-compose.yml      # postgres (pgvector/pgvector:pg16) + mailhog
├── alembic.ini             # alembic root config
├── alembic/                # async-aware migrations
│   ├── env.py
│   ├── script.py.mako
│   └── versions/
│       └── 20260523_0001_initial_schema.py
├── make.ps1                # task runner: up / migrate / seed / app / reset
├── .env.example
├── README.md
└── docs/
    └── design.md
```

Components landing in later steps (per `docs/design.md` §9.1): `app/`,
`mcp_servers/`, `memory/`, `skills/`, `seed/`, `evals/`, `frontend/`,
`tests/`.

---

## Stack

| Layer            | Choice                                  |
| ---------------- | --------------------------------------- |
| Agent runtime    | Claude Managed Agents (beta `managed-agents-2026-04-01`) |
| Local dev loop   | Claude Agent SDK (Python)               |
| Orchestrator     | Claude Opus 4.7                         |
| Specialists      | Claude Sonnet 4.6                       |
| Notification     | Claude Haiku 4.5                        |
| Tool protocol    | MCP (Python SDK), 6 mocked servers      |
| API              | FastAPI + Uvicorn (async)               |
| State + vectors  | Postgres 16 + pgvector + SQLAlchemy + asyncpg |
| Mail capture     | MailHog (SMTP :1025, UI :8025)          |
| Migrations       | alembic                                 |
| Deps             | uv                                      |

## Conventions

- Pydantic for every tool I/O schema
- Alembic migration for every schema change
- Idempotency keys on every side-effecting tool
- `run_id` propagated through every log line, span, and audit-log row

## Out of scope for the demo

Real upstream integrations, auth, multi-tenancy, multi-region, production UI.
See `docs/design.md` §10.3 for the full list.

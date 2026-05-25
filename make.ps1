# Windows PowerShell task runner for the Crew Change & Compliance
# Orchestrator demo. Mirrors a Unix Makefile.
#
# Usage:
#   .\make.ps1 up       # docker compose up -d
#   .\make.ps1 migrate  # alembic upgrade head
#   .\make.ps1 seed     # python -m seed.load
#   .\make.ps1 app      # uvicorn (auto-reload)
#   .\make.ps1 reset    # down -v + up + migrate + seed
#
# All targets assume `uv` is on PATH and a .env file exists at the repo root.

[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet("up", "down", "migrate", "seed", "app", "worker", "reset", "help")]
    [string]$Target = "help"
)

$ErrorActionPreference = "Stop"
$ScriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Definition
Set-Location $ScriptRoot

function Invoke-Up {
    Write-Host "==> docker compose up -d" -ForegroundColor Cyan
    docker compose up -d
    if ($LASTEXITCODE -ne 0) { throw "docker compose up failed" }
}

function Invoke-Down {
    Write-Host "==> docker compose down -v" -ForegroundColor Cyan
    docker compose down -v
    if ($LASTEXITCODE -ne 0) { throw "docker compose down failed" }
}

function Invoke-Migrate {
    Write-Host "==> alembic upgrade head" -ForegroundColor Cyan
    uv run alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw "alembic upgrade failed" }
}

function Invoke-Seed {
    Write-Host "==> python -m seed.load" -ForegroundColor Cyan
    uv run python -m seed.load
    if ($LASTEXITCODE -ne 0) { throw "seed.load failed" }
}

function Invoke-App {
    Write-Host "==> uvicorn app.api.main:app --reload --port 8000" -ForegroundColor Cyan
    uv run uvicorn app.api.main:app --reload --port 8000
}

function Invoke-Worker {
    Write-Host "==> python -m app.managed_agents.worker" -ForegroundColor Cyan
    Write-Host "    (Self-hosted Managed Agents worker; Ctrl+C to stop)"
    uv run python -m app.managed_agents.worker
}

function Invoke-Reset {
    Invoke-Down
    Invoke-Up
    Write-Host "==> waiting for postgres healthcheck..." -ForegroundColor Cyan
    $deadline = (Get-Date).AddSeconds(60)
    do {
        Start-Sleep -Seconds 2
        $status = (docker inspect -f '{{.State.Health.Status}}' cco-postgres 2>$null)
    } until ($status -eq "healthy" -or (Get-Date) -gt $deadline)
    if ($status -ne "healthy") { throw "postgres did not become healthy within 60s" }
    Invoke-Migrate
    Invoke-Seed
}

function Show-Help {
    Write-Host "Crew Change & Compliance Orchestrator -- task runner" -ForegroundColor Green
    Write-Host ""
    Write-Host "  up       Bring up Postgres + MailHog sidecars"
    Write-Host "  down     Tear down sidecars (keeps volumes)"
    Write-Host "  migrate  Run alembic upgrade head"
    Write-Host "  seed     Load demo seed data (3 vessels, 60 mariners, 30 docs)"
    Write-Host "  app      Run the FastAPI app with auto-reload"
    Write-Host "  worker   Run the self-hosted Managed Agents worker"
    Write-Host "  reset    down -v -> up -> migrate -> seed (full wipe)"
}

switch ($Target) {
    "up"      { Invoke-Up }
    "down"    { Invoke-Down }
    "migrate" { Invoke-Migrate }
    "seed"    { Invoke-Seed }
    "app"     { Invoke-App }
    "worker"  { Invoke-Worker }
    "reset"   { Invoke-Reset }
    default   { Show-Help }
}

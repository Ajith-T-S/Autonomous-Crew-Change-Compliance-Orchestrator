"""FastAPI application entry point.

Boots the app, wires the lifespan hooks (logging setup + engine disposal),
and exposes /health. Trigger/approval/runs routes will mount onto this
same `app` object as they land.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from pathlib import Path

from fastapi.responses import FileResponse

from app import __version__
from app.api.approvals import router as approvals_router
from app.api.triggers import router as triggers_router
from app.db import db_healthcheck, dispose_engine
from app.logging_config import configure_logging, get_logger

_FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    configure_logging()
    log = get_logger("app.lifespan")
    log.info("app_startup", version=__version__)

    # Crash recovery: scan runs table for orphans (status='running' with
    # a non-null checkpoint), re-launch each as a background task. Done
    # AFTER startup logging so any failure here is clearly attributable.
    # Local import to keep startup imports light + avoid orchestrator
    # modules loading just to serve /health.
    try:
        from app.orchestrator.resume import resume_orphan_runs
        resumed = await resume_orphan_runs()
        if resumed:
            log.info("orphan_runs_resumed",
                     count=len(resumed), run_ids=resumed)
    except Exception as exc:  # noqa: BLE001
        # Resume is best-effort; failing here must not block startup.
        log.error("orphan_resume_failed", error=str(exc))

    try:
        yield
    finally:
        await dispose_engine()
        log.info("app_shutdown")


app = FastAPI(
    title="Crew Change & Compliance Orchestrator",
    version=__version__,
    lifespan=lifespan,
)

# Trigger + run-lifecycle routes. /health stays mounted directly below.
app.include_router(triggers_router)
app.include_router(approvals_router)


@app.get("/approve.html", include_in_schema=False)
async def approve_page() -> FileResponse:
    """Serve the single-page approval UI as a one-off file route.

    Not using StaticFiles because we don't (yet) need to serve a tree --
    just this one HTML file. When other assets land, switch to
    `app.mount('/static', StaticFiles(directory=_FRONTEND_DIR))`.
    """
    return FileResponse(_FRONTEND_DIR / "approve.html",
                        media_type="text/html")


@app.get("/health", tags=["meta"])
async def health() -> JSONResponse:
    """Liveness + DB readiness in a single endpoint.

    Returns 200 when the database is reachable AND the pgvector extension
    is installed. Returns 503 otherwise -- this is the smallest gate that
    catches the two scaffolding mistakes most likely to bite the demo
    (Postgres down, migrations not run).
    """
    log = get_logger("app.health")
    try:
        checks = await db_healthcheck()
    except Exception as exc:  # noqa: BLE001 -- surface any DB failure
        log.error("health_check_failed", error=str(exc))
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "error": str(exc)},
        )

    if checks.get("pgvector") in (None, "missing"):
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "checks": checks},
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ok", "version": __version__, "checks": checks},
    )

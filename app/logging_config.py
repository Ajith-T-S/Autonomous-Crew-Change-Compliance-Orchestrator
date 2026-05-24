"""structlog configuration with run_id contextvar propagation.

Every log line that has a run_id in context (set via ``bind_run_id``)
automatically gets it injected. This is the single mechanism the design
calls for in CLAUDE.md: "run_id propagated through every log line, span,
and audit-log row".
"""

from __future__ import annotations

import logging
import sys
from contextvars import ContextVar
from typing import Any

import structlog

from app.settings import get_settings

run_id_var: ContextVar[str | None] = ContextVar("run_id", default=None)


def bind_run_id(run_id: str) -> None:
    """Bind a run_id to the current async context."""
    run_id_var.set(run_id)


def _add_run_id(_logger: Any, _name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    run_id = run_id_var.get()
    if run_id is not None:
        event_dict["run_id"] = run_id
    return event_dict


def configure_logging() -> None:
    """Idempotent structlog + stdlib logging setup.

    Everything writes to stderr. stdout is reserved -- the MCP servers
    talk JSON-RPC over stdout when run in stdio mode, so any stray log
    line on stdout corrupts the protocol. stderr is safe for both FastAPI
    (uvicorn separates the streams) and MCP sidecars.
    """
    level = getattr(logging, get_settings().log_level)
    logging.basicConfig(
        format="%(message)s",
        stream=sys.stderr,
        level=level,
        force=True,
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            _add_run_id,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.get_logger(name)

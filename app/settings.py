"""Application settings -- single source of truth, read from .env.

Every other module imports `get_settings()` rather than reading os.environ
directly. The lru_cache makes Settings effectively a singleton.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- Claude / Anthropic ----
    anthropic_api_key: str = Field(default="", validation_alias="ANTHROPIC_API_KEY")
    anthropic_beta: str = Field(
        default="managed-agents-2026-04-01", validation_alias="ANTHROPIC_BETA"
    )
    agent_id: str = Field(default="", validation_alias="AGENT_ID")
    env_id: str = Field(default="", validation_alias="ENV_ID")

    # ---- Managed Agents (Phase 1.5+ migration) ----
    # Created via scripts/setup_self_hosted.py + Console UI for the key.
    anthropic_environment_id: str = Field(
        default="", validation_alias="ANTHROPIC_ENVIRONMENT_ID"
    )
    anthropic_environment_key: str = Field(
        default="", validation_alias="ANTHROPIC_ENVIRONMENT_KEY"
    )

    # Model IDs per CLAUDE.md "Models" section. Overridable via env so a
    # developer can point at a current-gen model for local experimentation.
    orchestrator_model: str = Field(
        default="claude-opus-4-7", validation_alias="ORCHESTRATOR_MODEL"
    )
    specialist_model: str = Field(
        default="claude-sonnet-4-6", validation_alias="SPECIALIST_MODEL"
    )
    notification_model: str = Field(
        default="claude-haiku-4-5", validation_alias="NOTIFICATION_MODEL"
    )

    # ---- Database ----
    database_url: str = Field(
        default="postgresql+asyncpg://demo:demo@localhost:5432/cco",
        validation_alias="DATABASE_URL",
    )

    # ---- Mail ----
    smtp_host: str = Field(default="localhost:1025", validation_alias="SMTP_HOST")
    from_address: str = Field(
        default="ops@demo-shipping.example", validation_alias="FROM_ADDRESS"
    )
    approver_email: str = Field(
        default="reviewer@demo-shipping.example", validation_alias="APPROVER_EMAIL"
    )

    # ---- App ----
    ui_url: str = Field(default="http://localhost:8000", validation_alias="UI_URL")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = Field(
        default="INFO", validation_alias="LOG_LEVEL"
    )

    # ---- Observability ----
    langfuse_host: str = Field(default="", validation_alias="LANGFUSE_HOST")
    langfuse_public_key: str = Field(default="", validation_alias="LANGFUSE_PUBLIC_KEY")
    langfuse_secret_key: str = Field(default="", validation_alias="LANGFUSE_SECRET_KEY")

    # ---- HITL approval gate ----
    # Override via env (HITL_APPROVAL_TIMEOUT_SECONDS, HITL_APPROVAL_POLL_INTERVAL_SECONDS)
    # so verifiers can drive the timeout down to a few seconds.
    hitl_approval_timeout_seconds: int = Field(
        default=1800,  # 30 minutes -- design.md sec 8.3 calls for hours-long pauses
        ge=1,
        validation_alias="HITL_APPROVAL_TIMEOUT_SECONDS",
    )
    hitl_approval_poll_interval_seconds: float = Field(
        default=2.0,
        gt=0,
        validation_alias="HITL_APPROVAL_POLL_INTERVAL_SECONDS",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached Settings singleton."""
    return Settings()

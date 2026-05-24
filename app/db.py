"""Async SQLAlchemy engine + session factory.

Single process-wide engine, lazy-initialised. FastAPI routes use `get_db`
as a dependency; scripts/hooks use `session_scope()`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.settings import get_settings

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker[AsyncSession] | None = None


def get_engine() -> AsyncEngine:
    """Return the process-wide async engine, building it on first call."""
    global _engine
    if _engine is None:
        _engine = create_async_engine(
            get_settings().database_url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            future=True,
        )
    return _engine


def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    global _sessionmaker
    if _sessionmaker is None:
        _sessionmaker = async_sessionmaker(
            bind=get_engine(),
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _sessionmaker


@asynccontextmanager
async def session_scope() -> AsyncIterator[AsyncSession]:
    """Async context manager for non-FastAPI callers (scripts, hooks)."""
    async with get_sessionmaker()() as session:
        yield session


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency. Use as ``db: AsyncSession = Depends(get_db)``."""
    async with get_sessionmaker()() as session:
        yield session


async def db_healthcheck() -> dict[str, str]:
    """Run a SELECT 1 and report pgvector extension version.

    Returns a dict with 'db' and 'pgvector' keys. Raises on connection
    failure -- the caller is expected to translate that into HTTP 503.
    """
    async with get_sessionmaker()() as session:
        await session.execute(text("SELECT 1"))
        result = await session.execute(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
        vector_version = result.scalar_one_or_none()
    return {
        "db": "ok",
        "pgvector": vector_version or "missing",
    }


async def dispose_engine() -> None:
    """Drop the engine + its pool. Called on app shutdown."""
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None

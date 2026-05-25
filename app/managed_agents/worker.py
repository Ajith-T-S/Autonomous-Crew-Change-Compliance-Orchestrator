"""Self-hosted Managed Agents worker.

Runs locally, polls Anthropic's queue for sessions assigned to our
environment, claims them, and executes their custom-tool calls against
our local Postgres (and other local services).

Auth: uses the environment KEY (sk-ant-oat01-...), NOT your main API
key. Generate it once in the Console:
    https://platform.claude.com/workspaces/default/environments

Run:
    uv run python -m app.managed_agents.worker
    # or via make.ps1 worker

Prereqs in .env:
    ANTHROPIC_ENVIRONMENT_ID=env_...
    ANTHROPIC_ENVIRONMENT_KEY=sk-ant-oat01-...
"""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from anthropic import AsyncAnthropic
from anthropic.lib.environments import EnvironmentWorker

from app.logging_config import configure_logging, get_logger
from app.managed_agents.custom_tools import ALL_TOOLS
from app.settings import get_settings

configure_logging()
log = get_logger("ma.worker")


def _resolve_workdir() -> Path:
    """Pick a sensible workdir for skill downloads + tool scratch space.

    The SDK helper defaults to /workspace which doesn't exist on Windows.
    We use a project-relative ./.ma_workspace/ that we create on demand.
    """
    here = Path(__file__).resolve().parents[2]
    workdir = here / ".ma_workspace"
    workdir.mkdir(parents=True, exist_ok=True)
    return workdir


async def main() -> int:
    settings = get_settings()

    env_id = settings.anthropic_environment_id
    env_key = settings.anthropic_environment_key
    if not env_id or not env_key:
        print(
            "FAIL: ANTHROPIC_ENVIRONMENT_ID and ANTHROPIC_ENVIRONMENT_KEY "
            "must be set in .env.\n"
            "Run `uv run python -m scripts.setup_self_hosted` first to "
            "create the environment, then generate a key in the Console.",
            file=sys.stderr,
        )
        return 2

    workdir = _resolve_workdir()
    log.info(
        "worker_starting",
        environment_id=env_id,
        workdir=str(workdir),
        tools=[t.name for t in ALL_TOOLS],
    )
    print(f"=== Self-hosted MA worker starting ===")
    print(f"  environment: {env_id}")
    print(f"  workdir:     {workdir}")
    print(f"  tools:       {[t.name for t in ALL_TOOLS]}")
    print(f"  polling Anthropic for work...")
    print(f"  (Ctrl+C to stop cleanly)\n")

    # Per the docs: the worker auths with the environment KEY, not the
    # organization API key. The env key has limited scope (just claiming
    # work from this one environment).
    async with AsyncAnthropic(auth_token=env_key) as client:
        await EnvironmentWorker(
            client,
            environment_id=env_id,
            environment_key=env_key,
            tools=ALL_TOOLS,
            workdir=workdir,
        ).run()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(asyncio.run(main()))
    except KeyboardInterrupt:
        print("\nworker stopped (SIGINT)")
        sys.exit(0)

"""One-time setup: create the self-hosted Managed Agents environment.

After running this, you need to generate the environment KEY via the
Console UI -- there's no API endpoint for that (yet). The script prints
the URL + exact next steps.

Run:
    uv run python -m scripts.setup_self_hosted
"""

from __future__ import annotations

import asyncio
import sys

from anthropic import AsyncAnthropic

from app.logging_config import configure_logging
from app.settings import get_settings

configure_logging()


ENV_NAME = "cco-self-hosted"


async def main() -> int:
    settings = get_settings()
    if not settings.anthropic_api_key:
        print("FAIL: ANTHROPIC_API_KEY not set in .env", file=sys.stderr)
        return 2

    if settings.anthropic_environment_id:
        print(f"NOTE: ANTHROPIC_ENVIRONMENT_ID is already set "
              f"({settings.anthropic_environment_id})")
        print("Will check if it still exists; otherwise create a fresh one.\n")

    client = AsyncAnthropic(api_key=settings.anthropic_api_key)

    # If we have an env id already, verify it; if missing/archived, create new.
    existing = None
    if settings.anthropic_environment_id:
        try:
            existing = await client.beta.environments.retrieve(
                settings.anthropic_environment_id
            )
            print(f"Existing environment found: {existing.id} (name: {existing.name})")
        except Exception as exc:  # noqa: BLE001
            print(f"  retrieve failed ({exc}); will create a new env")
            existing = None

    if existing is None:
        env = await client.beta.environments.create(
            name=ENV_NAME,
            config={"type": "self_hosted"},
        )
        print(f"Created environment:")
        print(f"  id:   {env.id}")
        print(f"  name: {env.name}")
        env_id = env.id
    else:
        env_id = existing.id

    print()
    print("=" * 72)
    print("NEXT STEPS (one-time manual)")
    print("=" * 72)
    print()
    print("1. Open the Console:")
    print(f"   https://platform.claude.com/workspaces/default/environments")
    print()
    print(f"2. Find environment {env_id!r} (name {ENV_NAME!r})")
    print()
    print("3. Click 'Generate environment key' -- copy the sk-ant-oat01-... value")
    print()
    print("4. Add both lines to your .env file:")
    print(f"   ANTHROPIC_ENVIRONMENT_ID={env_id}")
    print(f"   ANTHROPIC_ENVIRONMENT_KEY=sk-ant-oat01-...   # paste here")
    print()
    print("5. Start the worker in one terminal:")
    print(f"   .\\make.ps1 worker")
    print()
    print("6. In another terminal, run the spike to send work to the worker:")
    print(f"   uv run python -m scripts.spike_self_hosted")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

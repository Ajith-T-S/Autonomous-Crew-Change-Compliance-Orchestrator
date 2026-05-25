"""Phase 1.5 spike -- self-hosted sandbox + custom tool, end-to-end.

Prerequisites:
    1. Run scripts/setup_self_hosted.py (one-time)
    2. Generate environment KEY in the Console (see setup output)
    3. Add ANTHROPIC_ENVIRONMENT_ID and ANTHROPIC_ENVIRONMENT_KEY to .env
    4. Start the worker: .\\make.ps1 worker  (in its own terminal)
    5. seed loaded so M001 exists (.\\make.ps1 seed)

What this script does:
    1. Pre-flight (env vars + worker reachable + DB seeded)
    2. Create an Agent that exposes our lookup_mariner custom tool
    3. Create a Session against the self-hosted environment
    4. Open SSE stream, send "look up M001"
    5. Observe events while the WORKER (in another process) handles the
       actual lookup against Postgres
    6. Assert: agent received a final answer naming Juan Dela Cruz
    7. Archive agent + session

Cost: ~$0.05-$0.30 (one short Sonnet conversation).
"""

from __future__ import annotations

import asyncio
import sys
import time

import anthropic
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging, get_logger
from app.managed_agents.custom_tools import agent_tools_spec
from app.settings import get_settings

configure_logging()
log = get_logger("spike.self_hosted")


async def preflight() -> tuple[str, str]:
    """Check env, DB, and self-hosted env id/key. Return (env_id, env_key)."""
    settings = get_settings()
    if not settings.anthropic_api_key:
        print("FAIL: ANTHROPIC_API_KEY not set in .env", file=sys.stderr)
        sys.exit(2)
    env_id = settings.anthropic_environment_id
    env_key = settings.anthropic_environment_key
    if not env_id:
        print("FAIL: ANTHROPIC_ENVIRONMENT_ID not set. Run "
              "`uv run python -m scripts.setup_self_hosted` first.",
              file=sys.stderr)
        sys.exit(2)
    if not env_key:
        print("FAIL: ANTHROPIC_ENVIRONMENT_KEY not set. Generate one in "
              "the Console (see setup output) and add to .env.",
              file=sys.stderr)
        sys.exit(2)
    print(f"  env_id:  {env_id}")
    print(f"  env_key: sk-ant-oat01-... (truncated)")

    try:
        async with session_scope() as session:
            row = (await session.execute(
                text("SELECT name FROM mariners WHERE id = 'M001'")
            )).first()
        if row is None:
            print("FAIL: M001 not in DB; run .\\make.ps1 seed first.",
                  file=sys.stderr)
            sys.exit(2)
        print(f"  postgres: M001 = {row.name!r}")
    except Exception as exc:
        print(f"FAIL: Postgres unreachable: {exc}", file=sys.stderr)
        sys.exit(2)

    return env_id, env_key


async def main() -> int:
    print("=== Phase 1.5 spike: self-hosted sandbox + custom tool ===\n")

    print("=== Pre-flight ===")
    env_id, _env_key = await preflight()
    print()

    settings = get_settings()
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    agent = None
    session_obj = None
    t0 = time.monotonic()

    try:
        # --- 1. Create the agent (Sonnet, one custom tool) ---
        print("=== 1. Create agent ===")
        agent = await client.beta.agents.create(
            name="cco-spike-self-hosted",
            model="claude-sonnet-4-6",
            system=(
                "You are a maritime crew database assistant. When asked to "
                "look up a mariner, use the lookup_mariner tool exactly "
                "once with the mariner id provided, then summarise the "
                "result in one sentence."
            ),
            tools=agent_tools_spec(),
        )
        print(f"  agent.id:      {agent.id}")
        print(f"  agent.version: {agent.version}\n")

        # --- 2. Create the session against our self-hosted env ---
        print("=== 2. Create session against self-hosted environment ===")
        session_obj = await client.beta.sessions.create(
            agent={"id": agent.id, "type": "agent"},
            environment_id=env_id,
            metadata={"purpose": "phase_1_5_spike"},
        )
        print(f"  session.id: {session_obj.id}\n")

        # --- 3. Stream + send user message ---
        print("=== 3. Open SSE stream + send user message ===\n")

        tool_use_seen = False
        agent_responded_after_tool = False
        idle_seen = False
        final_text: list[str] = []
        event_count = 0
        STREAM_BUDGET_SEC = 240  # 4 minutes; worker startup + tool exec

        stream = await client.beta.sessions.events.stream(session_obj.id)
        async with stream:
            await client.beta.sessions.events.send(
                session_obj.id,
                events=[{
                    "type": "user.message",
                    "content": [{
                        "type": "text",
                        "text": "Please look up mariner M001 and tell me "
                                "their rank and nationality in one sentence.",
                    }],
                }],
            )
            print("  user.message sent. Worker should claim and execute.\n")

            stream_started = time.monotonic()
            async for event in stream:
                event_count += 1
                if time.monotonic() - stream_started > STREAM_BUDGET_SEC:
                    print(f"  !! exceeded {STREAM_BUDGET_SEC}s budget")
                    break

                evt_type = getattr(event, "type", "?")
                print(f"  [{event_count:>2}] {evt_type}")

                if evt_type == "agent.message":
                    for block in getattr(event, "content", []) or []:
                        text_attr = getattr(block, "text", None)
                        if text_attr:
                            final_text.append(text_attr)
                            preview = text_attr[:100].replace("\n", " ")
                            print(f"        text: {preview}"
                                  f"{'...' if len(text_attr) > 100 else ''}")
                    if tool_use_seen:
                        agent_responded_after_tool = True

                elif evt_type == "agent.custom_tool_use":
                    tool_use_seen = True
                    tool_name = getattr(event, "name", "?")
                    tool_input = getattr(event, "input", {}) or {}
                    print(f"        tool:  {tool_name}")
                    print(f"        input: {tool_input}")
                    print(f"        (worker will execute; we just watch)")

                elif evt_type == "agent.custom_tool_result":
                    # The worker posted the result back; agent sees it next.
                    print(f"        (worker posted tool_result)")

                elif evt_type == "session.status_idle":
                    idle_seen = True
                    if tool_use_seen and not agent_responded_after_tool:
                        # First idle while waiting on worker; keep streaming.
                        print(f"        (idle pre-final-response; keep "
                              f"streaming)")
                    else:
                        print(f"        truly idle\n")
                        break

                elif evt_type.startswith("session.status"):
                    state = getattr(event, "state", None) or ""
                    print(f"        state: {state}")

        # --- 4. Verify ---
        elapsed = time.monotonic() - t0
        joined = " ".join(final_text)
        print(f"\n=== Findings (wall: {elapsed:.1f}s, events: {event_count}) ===")
        print(f"  tool_use seen:                 {tool_use_seen}")
        print(f"  agent responded after tool:    {agent_responded_after_tool}")
        print(f"  status_idle seen:              {idle_seen}")
        print(f"  final answer (joined): {joined[:200]}")

        # The agent's final answer should mention 'Juan' (the mariner) and
        # 'Chief Engineer' (the rank from our seed). Soft check; the model
        # may phrase differently.
        has_name = "juan" in joined.lower() or "dela cruz" in joined.lower()
        has_rank = "chief engineer" in joined.lower()
        print(f"  final answer names mariner:    {has_name}")
        print(f"  final answer names rank:       {has_rank}")

        passed = (
            tool_use_seen and agent_responded_after_tool
            and idle_seen and has_name and has_rank
        )
        print(f"\n{'SPIKE PASSED' if passed else 'SPIKE INCOMPLETE'}")
        return 0 if passed else 1

    finally:
        print("\n=== Cleanup ===")
        # NOTE: we DON'T archive the environment -- it has the user's
        # generated env_key and we want to reuse it across spikes.
        for name, target_id, archive_fn in (
            ("session",
             session_obj.id if session_obj else None,
             (lambda: client.beta.sessions.archive(session_obj.id))
                if session_obj else None),
            ("agent",
             agent.id if agent else None,
             (lambda: client.beta.agents.archive(agent.id))
                if agent else None),
        ):
            if archive_fn is None:
                continue
            try:
                await archive_fn()
                print(f"  archived {name} ({target_id})")
            except Exception as exc:  # noqa: BLE001
                print(f"  {name} archive failed: {exc}")
        await dispose_engine()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

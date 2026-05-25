"""Phase 1 Managed Agents spike -- end-to-end lifecycle proof.

Goal: validate the full Managed Agents loop on real infra before we
commit to the migration. We:

    1. Create one Agent with one CUSTOM TOOL (lookup_mariner).
    2. Create one cloud Environment.
    3. Create one Session against the agent.
    4. Open the SSE event stream.
    5. Send a user.message asking the agent to look up M001.
    6. Receive agent.tool_use, execute lookup_mariner against our
       Postgres (client-side), send back user.tool_result.
    7. Receive agent.message with final answer.
    8. Observe session.status_idle.
    9. Archive everything (no orphan resources).

Cost: ~$0.05-$0.50 of Sonnet tokens for one short conversation.

Pre-flight:
    - ANTHROPIC_API_KEY in .env
    - Docker postgres running
    - seed loaded (M001 present)

Run:
    uv run python -m scripts.spike_managed_agents
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from typing import Any

import anthropic
from sqlalchemy import text

from app.db import dispose_engine, session_scope
from app.logging_config import configure_logging, get_logger
from app.settings import get_settings

configure_logging()
log = get_logger("spike.ma")


# ---------------------------------------------------------------------------
# Tool definition (what MA agent sees)
# ---------------------------------------------------------------------------

LOOKUP_MARINER_TOOL: dict[str, Any] = {
    "type": "custom",
    "name": "lookup_mariner",
    "description": (
        "Look up a mariner by id in the crew database. Returns name, "
        "rank, nationality, and DP class. Returns found=false when the "
        "mariner doesn't exist."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "mariner_id": {
                "type": "string",
                "description": "Mariner id, e.g. 'M001'.",
            },
        },
        "required": ["mariner_id"],
    },
}


# ---------------------------------------------------------------------------
# Client-side tool dispatcher (the part MA can't reach -- our Postgres)
# ---------------------------------------------------------------------------

async def execute_lookup_mariner(mariner_id: str) -> dict[str, Any]:
    """Query our Postgres for the mariner. Returns the typed result."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                "SELECT id, name, rank, nationality, dp_class "
                "FROM mariners WHERE id = :mid"
            ),
            {"mid": mariner_id},
        )
        row = result.first()
    if row is None:
        return {"found": False, "mariner": None}
    return {
        "found": True,
        "mariner": {
            "id": row.id,
            "name": row.name,
            "rank": row.rank,
            "nationality": row.nationality,
            "dp_class": row.dp_class,
        },
    }


# ---------------------------------------------------------------------------
# Pre-flight (don't spend a cent if prereqs are missing)
# ---------------------------------------------------------------------------

async def preflight() -> None:
    settings = get_settings()
    if not settings.anthropic_api_key:
        print("FAIL: ANTHROPIC_API_KEY not set. Check .env and shell env.",
              file=sys.stderr)
        sys.exit(2)

    # Verify Postgres + M001 is seeded -- the tool dispatcher needs it.
    try:
        async with session_scope() as session:
            row = (await session.execute(
                text("SELECT id, name FROM mariners WHERE id = 'M001'")
            )).first()
        if row is None:
            print("FAIL: mariner M001 not in DB. Run .\\make.ps1 seed first.",
                  file=sys.stderr)
            sys.exit(2)
        print(f"  preflight: DB ok, mariner M001 = {row.name!r}")
    except Exception as exc:
        print(f"FAIL: Postgres unreachable: {exc}", file=sys.stderr)
        sys.exit(2)


# ---------------------------------------------------------------------------
# Spike main
# ---------------------------------------------------------------------------

async def main() -> int:
    print("=== Phase 1 spike: Managed Agents end-to-end ===\n")

    print("=== Pre-flight ===")
    await preflight()
    print()

    settings = get_settings()
    client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)

    agent = None
    env = None
    session_obj = None
    t0 = time.monotonic()

    try:
        # --- 1. Create the agent with the custom tool ---
        print("=== 1. Create agent (Sonnet, 1 custom tool) ===")
        agent = await client.beta.agents.create(
            name="cco-spike-mariner-lookup",
            model="claude-sonnet-4-6",
            system=(
                "You are a maritime crew database assistant. When asked to "
                "look up a mariner, use the lookup_mariner tool exactly "
                "once with the mariner id provided. After receiving the "
                "tool result, respond with a single sentence summarising "
                "what you found."
            ),
            tools=[LOOKUP_MARINER_TOOL],
        )
        print(f"  agent.id:      {agent.id}")
        print(f"  agent.version: {agent.version}\n")

        # --- 2. Create the environment (cloud sandbox) ---
        print("=== 2. Create cloud environment ===")
        env = await client.beta.environments.create(
            name="cco-spike-env",
            config={
                "type": "cloud",
                "networking": {"type": "unrestricted"},
            },
        )
        print(f"  environment.id: {env.id}\n")

        # --- 3. Create the session ---
        print("=== 3. Create session ===")
        session_obj = await client.beta.sessions.create(
            agent={"id": agent.id, "type": "agent"},
            environment_id=env.id,
            metadata={"purpose": "phase_1_spike",
                      "test_run": str(int(time.time()))},
        )
        print(f"  session.id: {session_obj.id}\n")

        # --- 4-8. Open stream, send message, dispatch tool, observe ---
        print("=== 4. Open SSE stream + send user message ===\n")

        tool_use_seen = False
        tool_result_sent = False
        idle_seen = False
        final_text: list[str] = []
        event_count = 0
        # Hard upper bound on streaming -- spike must finish quickly.
        STREAM_BUDGET_SEC = 300

        # State machine for the two-phase idle behaviour:
        #   - First status_idle after a tool_use = "paused, awaiting tool_result"
        #   - Second status_idle after our tool_result = "truly done"
        # We break on status_idle only when no tool_use is outstanding AND
        # we've at least seen the agent acknowledge our tool_result with a
        # follow-up agent.message (or the agent answered without ever
        # calling a tool, in which case first idle IS done).
        awaiting_post_tool_response = False

        # AsyncEvents.stream() is `async def` returning AsyncStream;
        # await first to get the stream object, then `async with` it for
        # deterministic cleanup of the underlying HTTP connection.
        stream = await client.beta.sessions.events.stream(session_obj.id)
        async with stream:
            await client.beta.sessions.events.send(
                session_obj.id,
                events=[{
                    "type": "user.message",
                    "content": [{
                        "type": "text",
                        "text": "Please look up mariner M001 and tell me "
                                "their rank and nationality.",
                    }],
                }],
            )
            print("  user.message sent; streaming events...\n")

            stream_started = time.monotonic()
            async for event in stream:
                event_count += 1
                if time.monotonic() - stream_started > STREAM_BUDGET_SEC:
                    print(f"  !! exceeded {STREAM_BUDGET_SEC}s stream budget;"
                          f" giving up")
                    break

                evt_type = getattr(event, "type", "?")
                print(f"  [{event_count:>2}] {evt_type}")

                # ---- agent text ----
                if evt_type == "agent.message":
                    for block in getattr(event, "content", []) or []:
                        text_attr = getattr(block, "text", None)
                        if text_attr:
                            final_text.append(text_attr)
                            preview = text_attr[:80].replace("\n", " ")
                            print(f"        text: {preview}"
                                  f"{'...' if len(text_attr) > 80 else ''}")
                    # If we were waiting on the agent to ACK our tool_result,
                    # an agent.message after that means we're in the
                    # follow-up phase -- next idle will be truly done.
                    if tool_result_sent:
                        awaiting_post_tool_response = False

                # ---- agent wants to call a custom tool ----
                # Note: custom tools fire as `agent.custom_tool_use`, NOT
                # `agent.tool_use`. The docs' quickstart uses built-in
                # tools (agent_toolset_20260401) which fire as the latter.
                elif evt_type == "agent.custom_tool_use":
                    tool_use_seen = True
                    tool_name = getattr(event, "name", "?")
                    tool_input = getattr(event, "input", {}) or {}
                    tool_use_id = getattr(event, "id", None)
                    print(f"        tool:  {tool_name}")
                    print(f"        input: {tool_input}")
                    print(f"        id:    {tool_use_id}")

                    if tool_name == "lookup_mariner":
                        mid = tool_input.get("mariner_id", "")
                        result = await execute_lookup_mariner(mid)
                        print(f"        executed -> {result}")

                        # user.tool_result.content is a LIST OF BLOCKS,
                        # not a JSON string. We wrap the JSON in one TextBlock.
                        await client.beta.sessions.events.send(
                            session_obj.id,
                            events=[{
                                "type": "user.tool_result",
                                "tool_use_id": tool_use_id,
                                "content": [{
                                    "type": "text",
                                    "text": json.dumps(result),
                                }],
                            }],
                        )
                        tool_result_sent = True
                        awaiting_post_tool_response = True
                        print("        user.tool_result sent back\n")
                    else:
                        print(f"        !! unexpected tool {tool_name!r}; "
                              f"not dispatching")

                # ---- session lifecycle ----
                elif evt_type == "session.status_idle":
                    idle_seen = True
                    if awaiting_post_tool_response:
                        # First idle = "paused, waiting on us." MA will
                        # wake back up when our tool_result is processed.
                        print("        (idle while awaiting post-tool "
                              "response; keep streaming)")
                    else:
                        print("        truly idle; closing stream\n")
                        break
                elif evt_type.startswith("session.status"):
                    state = getattr(event, "state", None) or ""
                    print(f"        state: {state}")

            else:
                print("  stream ended without status_idle")

        # --- Findings ---
        elapsed = time.monotonic() - t0
        print(f"\n=== Findings (wall: {elapsed:.1f}s, events: {event_count}) ===")
        print(f"  tool_use seen:      {tool_use_seen}")
        print(f"  tool_result sent:   {tool_result_sent}")
        print(f"  status_idle seen:   {idle_seen}")
        print(f"  final agent text:   {' '.join(final_text)[:200]}")

        passed = tool_use_seen and tool_result_sent and idle_seen
        result_line = "SPIKE PASSED" if passed else "SPIKE INCOMPLETE"
        print(f"\n{result_line}")
        return 0 if passed else 1

    finally:
        # Always clean up, even on exception. Archive >> delete -- archive
        # is reversible; delete is final.
        print("\n=== Cleanup (archive resources) ===")
        for name, fn in (
            ("session", (lambda: client.beta.sessions.archive(session_obj.id))
                          if session_obj else None),
            ("environment", (lambda: client.beta.environments.archive(env.id))
                              if env else None),
            ("agent", (lambda: client.beta.agents.archive(agent.id))
                       if agent else None),
        ):
            if fn is None:
                continue
            try:
                await fn()
                print(f"  archived {name}")
            except Exception as exc:  # noqa: BLE001
                print(f"  {name} archive failed (ok in spike): {exc}")
        await dispose_engine()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

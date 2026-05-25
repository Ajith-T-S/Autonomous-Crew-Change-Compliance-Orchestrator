"""Generic Managed Agents session runner.

Drives ONE session against a self-hosted environment to completion.
Tool execution happens in the separately-running EnvironmentWorker
process; this runner only opens the SSE stream, sends the brief, and
collects the final agent.message text.

State machine for the two-phase idle behaviour:
    1. agent emits messages + custom_tool_use events
    2. session.status_idle fires while the agent waits on the worker
       (we MUST NOT treat this as 'done')
    3. worker posts user.custom_tool_result
    4. agent resumes, emits more events, eventually final agent.message
    5. session.status_idle fires for real -- break here

A separate budget guards against the session hanging indefinitely
(e.g. worker crashed mid-flight).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

import anthropic

from app.logging_config import get_logger

log = get_logger("ma.session_runner")


@dataclass
class SessionRunResult:
    """What the runner returns when a session finishes (or fails)."""

    session_id: str
    final_text: str
    event_count: int
    tool_use_count: int
    elapsed_sec: float
    truly_idle: bool          # session.status_idle was reached after final answer
    timed_out: bool           # ran out of wall-clock budget
    events_seen: list[str]    # event types in order (for debugging)


class SessionRunnerError(Exception):
    """Raised when session creation or streaming fails unrecoverably."""


async def run_session(
    *,
    client: anthropic.AsyncAnthropic,
    agent_id: str,
    environment_id: str,
    user_text: str,
    metadata: dict[str, str] | None = None,
    max_wait_sec: float = 240.0,
) -> SessionRunResult:
    """Open a session against (agent, env), send user_text, collect agent text.

    The CALLER is responsible for archiving the session afterward (we
    return the session_id so they can). We don't archive here so callers
    can inspect the session in the Console after a failed run if needed.

    Raises:
        SessionRunnerError: if session.create fails outright. Stream
            failures and tool errors propagate via the SDK's normal
            exception types; we re-raise.
    """
    t0 = time.monotonic()

    # ---- 1. Create the session ----
    try:
        session = await client.beta.sessions.create(
            agent={"id": agent_id, "type": "agent"},
            environment_id=environment_id,
            metadata=metadata or {},
        )
    except Exception as exc:  # noqa: BLE001 -- surface as our type
        raise SessionRunnerError(f"sessions.create failed: {exc}") from exc

    log.info(
        "session_started",
        session_id=session.id,
        agent_id=agent_id,
        environment_id=environment_id,
    )

    # ---- 2. Stream + send ----
    final_text_parts: list[str] = []
    events_seen: list[str] = []
    tool_use_count = 0
    awaiting_post_tool_response = False
    truly_idle = False
    timed_out = False
    event_count = 0

    stream = await client.beta.sessions.events.stream(session.id)
    async with stream:
        await client.beta.sessions.events.send(
            session.id,
            events=[{
                "type": "user.message",
                "content": [{"type": "text", "text": user_text}],
            }],
        )

        stream_started = time.monotonic()
        async for event in stream:
            event_count += 1
            if time.monotonic() - stream_started > max_wait_sec:
                timed_out = True
                log.warning(
                    "session_stream_timed_out",
                    session_id=session.id,
                    max_wait_sec=max_wait_sec,
                    events_so_far=event_count,
                )
                break

            evt_type = getattr(event, "type", "?")
            events_seen.append(evt_type)

            if evt_type == "agent.message":
                for block in getattr(event, "content", []) or []:
                    text_attr = getattr(block, "text", None)
                    if text_attr:
                        final_text_parts.append(text_attr)
                if awaiting_post_tool_response:
                    awaiting_post_tool_response = False

            elif evt_type == "agent.custom_tool_use":
                tool_use_count += 1
                awaiting_post_tool_response = True
                # The worker (separate process) handles execution; we
                # just track that one is in flight.

            elif evt_type == "session.status_idle":
                if awaiting_post_tool_response:
                    # The "paused, waiting for worker" idle. Keep listening.
                    continue
                truly_idle = True
                break

    elapsed = time.monotonic() - t0
    final_text = "".join(final_text_parts)
    log.info(
        "session_finished",
        session_id=session.id,
        event_count=event_count,
        tool_use_count=tool_use_count,
        elapsed_sec=elapsed,
        truly_idle=truly_idle,
        timed_out=timed_out,
    )

    return SessionRunResult(
        session_id=session.id,
        final_text=final_text,
        event_count=event_count,
        tool_use_count=tool_use_count,
        elapsed_sec=elapsed,
        truly_idle=truly_idle,
        timed_out=timed_out,
        events_seen=events_seen,
    )

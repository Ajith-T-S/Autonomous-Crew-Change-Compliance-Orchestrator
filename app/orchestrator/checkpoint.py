"""Checkpoint save/load for the orchestrator's resumable run loop.

State persisted per checkpoint:
    messages          -- the full conversation list (assistant + user blocks)
    step              -- step number that produced this checkpoint
    in_tokens         -- cumulative input tokens charged so far
    out_tokens        -- cumulative output tokens charged so far

The anthropic SDK returns response.content as a list of typed blocks
(TextBlock / ToolUseBlock / etc.). They're pydantic models and have
.model_dump(mode='json'). We dump each block so the messages list is
JSON-safe before persistence. On load we hand the dicts back to the
anthropic SDK -- it accepts both pydantic objects and dicts in the
messages parameter, so no rehydration is needed.

design.md sec 8.2: "Each side-effecting tool call carries an
idempotency key derived from run id + step id, so a replayed tool call
is a no-op."
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from app.db import session_scope
from app.logging_config import get_logger

log = get_logger("orchestrator.checkpoint")


@dataclass
class CheckpointState:
    """In-memory snapshot loaded from a runs row."""

    messages: list[dict[str, Any]]
    step: int                # last completed step (resume picks up step+1)
    in_tokens: int
    out_tokens: int


def serialize_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Make a messages list JSON-safe.

    The anthropic SDK's response.content has typed pydantic blocks; we
    convert them to plain dicts via .model_dump(mode='json'). All other
    shapes (str, dict, list of dict) pass through unchanged.
    """
    out: list[dict[str, Any]] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            out.append({"role": msg["role"], "content": content})
        elif isinstance(content, list):
            new_content: list[Any] = []
            for block in content:
                if hasattr(block, "model_dump"):
                    new_content.append(block.model_dump(mode="json"))
                elif isinstance(block, dict):
                    new_content.append(block)
                else:
                    # Best-effort fallback. Should be unreachable.
                    new_content.append(dict(block))
            out.append({"role": msg["role"], "content": new_content})
        else:
            # Unknown content shape; pass through verbatim.
            out.append(msg)
    return out


async def save_checkpoint(
    run_id: str,
    *,
    messages: list[dict[str, Any]],
    step: int,
    in_tokens: int,
    out_tokens: int,
) -> None:
    """Persist the current loop state to the runs row.

    Called after each successful loop iteration. The transaction
    boundary is one statement -- this is intentionally cheap on the
    hot path.
    """
    payload = json.dumps(serialize_messages(messages))
    async with session_scope() as session:
        await session.execute(
            text(
                """
                UPDATE runs
                SET messages_checkpoint = CAST(:msgs AS jsonb),
                    step_checkpoint = :step,
                    in_tokens_checkpoint = :in_t,
                    out_tokens_checkpoint = :out_t,
                    updated_at = now()
                WHERE id = :rid
                """
            ),
            {
                "msgs": payload,
                "step": step,
                "in_t": in_tokens,
                "out_t": out_tokens,
                "rid": run_id,
            },
        )
        await session.commit()
    log.info(
        "checkpoint_saved",
        run_id=run_id,
        step=step,
        in_tokens=in_tokens,
        out_tokens=out_tokens,
        bytes=len(payload),
    )


async def load_checkpoint(run_id: str) -> CheckpointState | None:
    """Return the persisted state for `run_id`, or None if no checkpoint."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                SELECT messages_checkpoint, step_checkpoint,
                       in_tokens_checkpoint, out_tokens_checkpoint
                FROM runs WHERE id = :rid
                """
            ),
            {"rid": run_id},
        )
        row = result.first()
    if row is None or row.messages_checkpoint is None:
        return None
    # asyncpg returns JSONB as already-parsed Python objects.
    messages = row.messages_checkpoint
    if isinstance(messages, str):
        messages = json.loads(messages)
    return CheckpointState(
        messages=messages,
        step=int(row.step_checkpoint or 0),
        in_tokens=int(row.in_tokens_checkpoint or 0),
        out_tokens=int(row.out_tokens_checkpoint or 0),
    )


async def mark_resumed(run_id: str) -> int:
    """Bump resumed_count and stamp resumed_at. Returns new count."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                """
                UPDATE runs
                SET resumed_count = resumed_count + 1,
                    resumed_at = :now,
                    updated_at = :now
                WHERE id = :rid
                RETURNING resumed_count
                """
            ),
            {"now": datetime.now(timezone.utc), "rid": run_id},
        )
        count = int(result.scalar_one())
        await session.commit()
    log.info("run_resumed", run_id=run_id, resumed_count=count)
    return count

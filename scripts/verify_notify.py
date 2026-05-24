"""End-to-end verification for the notify MCP server.

Exercises:
    1. Validation: invalid email address is rejected before SMTP.
    2. Happy path: send_message dispatches to MailHog AND writes
       paired rows to `messages` and `audit_log`.
    3. Idempotency: same idempotency_key returns status='idempotent_replay'
       with no new MailHog email, no new messages row, no new audit row.
    4. Different idempotency_key with the same content is a NEW send.

Uses a unique run_id per verifier run so we never trample on
data left behind by other verifiers or real runs.

Run:
    uv run python -m scripts.verify_notify
"""

from __future__ import annotations

import asyncio
import sys
import uuid
from typing import Any

import httpx
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from sqlalchemy import text

from app.db import dispose_engine, session_scope

MAILHOG_API = "http://localhost:8025/api/v1/messages"


def _scalar(result: Any) -> dict[str, Any]:
    assert result.structuredContent is not None, "expected structuredContent"
    return dict(result.structuredContent)


async def _mailhog_count() -> int:
    async with httpx.AsyncClient(timeout=5.0) as client:
        r = await client.get(MAILHOG_API)
        r.raise_for_status()
        return len(r.json())


async def _mailhog_clear() -> None:
    async with httpx.AsyncClient(timeout=5.0) as client:
        await client.delete(MAILHOG_API)


async def _count_rows(table: str, run_id: str) -> int:
    async with session_scope() as session:
        result = await session.execute(
            text(f"SELECT COUNT(*) FROM {table} WHERE run_id = :rid"),
            {"rid": run_id},
        )
        return int(result.scalar_one())


async def main() -> int:
    run_id = f"verify_notify_{uuid.uuid4().hex[:8]}"
    print("run_id:", run_id)

    # Reset MailHog inbox so counts are unambiguous.
    await _mailhog_clear()
    assert await _mailhog_count() == 0, "MailHog inbox didn't clear"

    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "mcp_servers.notify.server"],
    )

    try:
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()

                tools = await session.list_tools()
                tool_names = sorted(t.name for t in tools.tools)
                print("tools:", tool_names)
                assert tool_names == ["send_message"], (
                    f"unexpected tool surface: {tool_names}"
                )

                # ---- 1. Email validation: invalid address rejected ----
                r = await session.call_tool(
                    "send_message",
                    {
                        "to": "not-an-email",
                        "subject": "Test",
                        "body": "Test body",
                        "audience": "ops",
                        "run_id": run_id,
                        "idempotency_key": f"{run_id}:invalid",
                    },
                )
                # FastMCP surfaces pydantic ValidationError as isError=true.
                assert r.isError, "expected validation failure for bad email"
                print("validation: bad email rejected (isError=True)")
                assert await _mailhog_count() == 0, "no send should have happened"

                # ---- 2. Happy path: chase email to a "mariner" ----
                key1 = f"{run_id}:chase:M002"
                r = await session.call_tool(
                    "send_message",
                    {
                        "to": "anand.pillai@demo-shipping.example",
                        "subject": "[CCO] STCW renewal required",
                        "body": "Your STCW certificate has expired. "
                                "Please upload a renewal to the crewing portal.",
                        "audience": "mariner",
                        "run_id": run_id,
                        "idempotency_key": key1,
                        "template_id": "chase_cert_stcw",
                    },
                )
                data = _scalar(r)
                print("send #1:", data["status"], data["message_id"])
                assert data["status"] == "sent"
                assert data["idempotency_key"] == key1
                assert data["sent_at"] is not None
                msg1_id = data["message_id"]

                # MailHog should now have exactly 1 email.
                assert await _mailhog_count() == 1
                # DB rows should each be exactly 1 for this run_id.
                assert await _count_rows("messages", run_id) == 1
                assert await _count_rows("audit_log", run_id) == 1

                # ---- 3. Idempotency: same key -> replay, no side effects ----
                r = await session.call_tool(
                    "send_message",
                    {
                        "to": "anand.pillai@demo-shipping.example",
                        "subject": "[CCO] STCW renewal required",
                        "body": "Your STCW certificate has expired.",
                        "audience": "mariner",
                        "run_id": run_id,
                        "idempotency_key": key1,  # same key
                        "template_id": "chase_cert_stcw",
                    },
                )
                data = _scalar(r)
                print("send #2 (same key):", data["status"], data["message_id"])
                assert data["status"] == "idempotent_replay"
                assert data["message_id"] == msg1_id, (
                    "replay should return the same message_id"
                )
                # No NEW side effects.
                assert await _mailhog_count() == 1, "replay must not resend"
                assert await _count_rows("messages", run_id) == 1
                assert await _count_rows("audit_log", run_id) == 1

                # ---- 4. Different idempotency_key -> new send ----
                key2 = f"{run_id}:chase:M004"
                r = await session.call_tool(
                    "send_message",
                    {
                        "to": "mei.chen@demo-shipping.example",
                        "subject": "[CCO] Missing certifications",
                        "body": "Please file STCW, medical, and vaccination.",
                        "audience": "mariner",
                        "run_id": run_id,
                        "idempotency_key": key2,
                    },
                )
                data = _scalar(r)
                print("send #3 (new key):", data["status"], data["message_id"])
                assert data["status"] == "sent"
                assert data["message_id"] != msg1_id
                assert await _mailhog_count() == 2
                assert await _count_rows("messages", run_id) == 2
                assert await _count_rows("audit_log", run_id) == 2

        # Spot-check the MailHog payload to confirm headers + body landed.
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.get(MAILHOG_API)
            inbox = r.json()
        subjects = sorted(
            m["Content"]["Headers"]["Subject"][0] for m in inbox
        )
        print("MailHog inbox subjects:", subjects)
        assert subjects == [
            "[CCO] Missing certifications",
            "[CCO] STCW renewal required",
        ]
        # All emails should carry the X-CCO-Run-Id header for this verifier.
        for m in inbox:
            assert m["Content"]["Headers"]["X-CCO-Run-Id"][0] == run_id
    finally:
        await dispose_engine()

    print("\nALL CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))

"""notify MCP server -- one tool: send_message.

The first side-effecting tool in the codebase, so it establishes the
idempotency-key pattern called out in CLAUDE.md:

    "idempotency keys on every side-effecting tool"

Flow per call:
    1. Validate inputs (email address, lengths) via pydantic.
    2. Check `messages.idempotency_key` -- if hit, return the prior
       record without re-sending (status=idempotent_replay).
    3. Otherwise compose RFC 5322, send via aiosmtplib to MailHog,
       and insert paired `messages` + `audit_log` rows in ONE
       transaction so a partial write can't desync the two.

Run standalone:
    uv run python -m mcp_servers.notify.server
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from mcp.server.fastmcp import FastMCP
from sqlalchemy import text

from app.db import session_scope
from app.logging_config import configure_logging, get_logger
from app.mail import send_email
from mcp_servers.notify.schemas import SendMessageRequest, SendMessageResult

configure_logging()
log = get_logger("mcp.notify")

mcp = FastMCP(
    name="notify",
    instructions=(
        "Send an outbound email. ALWAYS supply a stable idempotency_key "
        "derived from run_id + step + recipient (e.g. "
        "'{run_id}:chase_cert:{mariner_id}'); a repeated key is a no-op "
        "and returns the prior record. The tool writes a row to the "
        "messages table and an entry to the audit log for every call."
    ),
)


async def _send_smtp(req: SendMessageRequest) -> datetime:
    """Compose + send. Custom headers carry run_id/audience for MailHog UI."""
    headers = {
        "X-CCO-Run-Id": req.run_id,
        "X-CCO-Audience": req.audience,
        "X-CCO-Idempotency-Key": req.idempotency_key,
    }
    if req.template_id:
        headers["X-CCO-Template-Id"] = req.template_id
    return await send_email(
        to=req.to,
        subject=req.subject,
        body=req.body,
        headers=headers,
    )


async def _lookup_existing(idempotency_key: str) -> dict[str, Any] | None:
    """Return the prior message row for this key, or None if first time."""
    async with session_scope() as session:
        result = await session.execute(
            text(
                "SELECT id, idempotency_key, status, to_address, subject, "
                "audience, run_id, sent_at "
                "FROM messages WHERE idempotency_key = :key"
            ),
            {"key": idempotency_key},
        )
        row = result.first()
    if row is None:
        return None
    return dict(row._mapping)  # noqa: SLF001


async def _record(
    *,
    message_id: str,
    req: SendMessageRequest,
    sent_at: datetime,
) -> None:
    """Insert paired messages + audit_log rows in one transaction."""
    async with session_scope() as session:
        async with session.begin():
            await session.execute(
                text(
                    """
                    INSERT INTO messages (
                        id, run_id, audience, template_id,
                        to_address, subject, body, status,
                        idempotency_key, sent_at
                    ) VALUES (
                        :id, :run_id, :audience, :template_id,
                        :to_address, :subject, :body, 'sent',
                        :idempotency_key, :sent_at
                    )
                    """
                ),
                {
                    "id": message_id,
                    "run_id": req.run_id,
                    "audience": req.audience,
                    "template_id": req.template_id,
                    "to_address": req.to,
                    "subject": req.subject,
                    "body": req.body,
                    "idempotency_key": req.idempotency_key,
                    "sent_at": sent_at,
                },
            )
            await session.execute(
                text(
                    """
                    INSERT INTO audit_log (
                        run_id, step_id, actor, event,
                        payload, idempotency_key
                    ) VALUES (
                        :run_id, :step_id, :actor, 'message_sent',
                        CAST(:payload AS json), :idempotency_key
                    )
                    """
                ),
                {
                    "run_id": req.run_id,
                    "step_id": req.template_id,  # nullable
                    "actor": "notify",
                    "payload": (
                        f'{{"message_id": "{message_id}", '
                        f'"to": "{req.to}", "audience": "{req.audience}"}}'
                    ),
                    "idempotency_key": req.idempotency_key,
                },
            )


@mcp.tool()
async def send_message(
    to: str,
    subject: str,
    body: str,
    audience: str,
    run_id: str,
    idempotency_key: str,
    template_id: str | None = None,
) -> SendMessageResult:
    """Send an outbound email via the configured SMTP host (MailHog in dev).

    Args:
        to: Recipient email address. Validated -- a malformed or
            obviously-hallucinated address raises before any send happens.
        subject: 1-256 chars.
        body: Plain text body. HTML is not supported in this iteration.
        audience: One of 'master', 'ops', 'mariner', 'reviewer', 'agent'.
            Stored on the messages row for filtering and reporting.
        run_id: The run this notification belongs to. Propagated to
            the audit log and as an X-CCO-Run-Id header.
        idempotency_key: Stable retry key. A second call with the same
            key is a no-op and returns the original record
            (status='idempotent_replay').
        template_id: Optional id of a procedural-memory template. Stored
            on the messages row; no rendering happens yet.

    Returns:
        SendMessageResult with status='sent' on first call and
        'idempotent_replay' on a repeated idempotency_key.
    """
    # Validate up front so a bad address never reaches SMTP.
    req = SendMessageRequest(
        to=to,
        subject=subject,
        body=body,
        audience=audience,
        run_id=run_id,
        idempotency_key=idempotency_key,
        template_id=template_id,
    )

    existing = await _lookup_existing(req.idempotency_key)
    if existing is not None:
        log.info(
            "idempotent_replay",
            idempotency_key=req.idempotency_key,
            message_id=existing["id"],
            run_id=req.run_id,
        )
        return SendMessageResult(
            message_id=existing["id"],
            idempotency_key=req.idempotency_key,
            status="idempotent_replay",
            to_address=existing["to_address"],
            subject=existing["subject"],
            audience=existing["audience"],
            run_id=existing["run_id"],
            sent_at=existing["sent_at"],
        )

    log.info(
        "send_message",
        to=req.to,
        audience=req.audience,
        run_id=req.run_id,
        idempotency_key=req.idempotency_key,
    )

    message_id = f"msg_{uuid.uuid4().hex[:12]}"
    sent_at = await _send_smtp(req)
    await _record(message_id=message_id, req=req, sent_at=sent_at)

    return SendMessageResult(
        message_id=message_id,
        idempotency_key=req.idempotency_key,
        status="sent",
        to_address=req.to,
        subject=req.subject,
        audience=req.audience,
        run_id=req.run_id,
        sent_at=sent_at,
    )


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()

"""Shared SMTP send helper.

Used by:
    - notify MCP server (agent-driven sends)
    - HITL approval gate in app.orchestrator.host_tools (system-driven sends)

Both speak the same MailHog plain-SMTP transport in development; the same
code will run against production SMTP in the future.
"""

from __future__ import annotations

from datetime import datetime, timezone
from email.message import EmailMessage

import aiosmtplib

from app.settings import get_settings


def parse_smtp_host(host_str: str) -> tuple[str, int]:
    """'localhost:1025' -> ('localhost', 1025). Port is required."""
    if ":" not in host_str:
        raise ValueError(
            f"SMTP_HOST must be host:port, got {host_str!r}. "
            "Set SMTP_HOST=localhost:1025 in .env."
        )
    host, port_s = host_str.rsplit(":", 1)
    return host, int(port_s)


async def send_email(
    *,
    to: str,
    subject: str,
    body: str,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> datetime:
    """Send a plain-text email via the configured SMTP host.

    Returns sent_at (UTC). Caller is responsible for any DB recording.

    Args:
        to: Recipient email address. Should already be validated by the
            caller (e.g. via pydantic's EmailStr).
        subject: Message subject.
        body: Plain-text body.
        headers: Optional custom headers (e.g. X-CCO-Run-Id). Added to
            the message verbatim.
        timeout: SMTP timeout in seconds.
    """
    settings = get_settings()
    host, port = parse_smtp_host(settings.smtp_host)

    msg = EmailMessage()
    msg["From"] = settings.from_address
    msg["To"] = to
    msg["Subject"] = subject
    for k, v in (headers or {}).items():
        msg[k] = v
    msg.set_content(body)

    # MailHog accepts plain SMTP, no STARTTLS, no auth.
    await aiosmtplib.send(msg, hostname=host, port=port, timeout=timeout)
    return datetime.now(timezone.utc)

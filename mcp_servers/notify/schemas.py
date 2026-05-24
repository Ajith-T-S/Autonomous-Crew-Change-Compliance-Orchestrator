"""Pydantic I/O schemas for the notify tool surface.

Validation lives here so a hallucinated email address, an empty subject,
or an over-long idempotency key fails before SMTP is ever opened.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

#: Closed vocabulary of audiences the agents may target. Free text would
#: drift across prompts.
Audience = Literal["master", "ops", "mariner", "reviewer", "agent"]


class SendMessageRequest(BaseModel):
    """Internal validation shape -- the tool signature is flat for FastMCP."""

    to: EmailStr
    subject: str = Field(min_length=1, max_length=256)
    body: str = Field(min_length=1)
    audience: str = Field(
        description="One of: master, ops, mariner, reviewer, agent."
    )
    run_id: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=128)
    template_id: str | None = Field(default=None, max_length=64)


class SendMessageResult(BaseModel):
    """Return type for send_message.

    `status="sent"`              -- email was just dispatched.
    `status="idempotent_replay"` -- a prior call with this idempotency_key
                                    already sent; returning the original
                                    record without re-sending.
    """

    model_config = ConfigDict(from_attributes=True)

    message_id: str
    idempotency_key: str
    status: Literal["sent", "idempotent_replay"]
    to_address: str
    subject: str
    audience: str
    run_id: str
    sent_at: datetime | None = None

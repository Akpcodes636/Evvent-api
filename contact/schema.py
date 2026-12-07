import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from model.contact import ContactMessageStatus


def _one_line(value: str | None) -> str | None:
    """Collapse whitespace so the value is safe to use in an email subject."""
    if value is None:
        return None
    return re.sub(r"\s+", " ", value).strip()


class ContactMessageRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=120, examples=["Ada Obi"])
    email: EmailStr = Field(examples=["ada@example.com"])
    topic: str | None = Field(
        default=None,
        max_length=120,
        description='Answer to "What is this about?" (optional).',
        examples=["Refund for my ticket"],
    )
    message: str = Field(min_length=10, max_length=5000, examples=["Hi, I bought two tickets but..."])
    # Hidden "honeypot" field. Real users never fill it, so a value means a bot.
    website: str | None = Field(default=None, max_length=200, description="Leave empty.")

    @field_validator("full_name", "topic")
    @classmethod
    def _strip_line(cls, v: str | None) -> str | None:
        v = _one_line(v)
        return v or None

    @field_validator("full_name")
    @classmethod
    def _name_required(cls, v: str | None) -> str:
        if not v:
            raise ValueError("Full name is required")
        return v

    @field_validator("message")
    @classmethod
    def _strip_message(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 10:
            raise ValueError("Message must be at least 10 characters")
        return v


class ContactMessageResponse(BaseModel):
    message: str


# ---------------------------------------------------------------------------
# Admin dashboard
# ---------------------------------------------------------------------------

class ContactMessageItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    full_name: str
    email: str
    topic: str | None
    message: str
    status: ContactMessageStatus
    created_at: datetime
    updated_at: datetime


class ContactMessageCounts(BaseModel):
    new: int
    read: int
    resolved: int
    total: int


class ContactMessagePage(BaseModel):
    items: list[ContactMessageItem]
    total: int = Field(description="Messages matching the current filters")
    limit: int
    offset: int
    counts: ContactMessageCounts = Field(description="Totals per status, ignoring filters (for tabs and badges)")


class ContactMessageStatusUpdate(BaseModel):
    status: ContactMessageStatus

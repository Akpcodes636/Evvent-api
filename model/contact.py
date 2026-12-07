from datetime import datetime
from enum import Enum
import uuid

from sqlalchemy import Column, DateTime, String, Text
from sqlmodel import Field, SQLModel


class ContactMessageStatus(str, Enum):
    new = "new"            # not opened by an admin yet
    read = "read"          # opened, not dealt with
    resolved = "resolved"  # answered / closed


class ContactMessage(SQLModel, table=True):
    """A "Send us a message" contact form submission."""

    __tablename__ = "contact_messages"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    full_name: str = Field(sa_column=Column(String(120), nullable=False))
    email: str = Field(sa_column=Column(String(320), nullable=False, index=True))
    topic: str | None = Field(default=None, sa_column=Column(String(120), nullable=True))
    message: str = Field(sa_column=Column(Text, nullable=False))
    status: ContactMessageStatus = Field(
        default=ContactMessageStatus.new,
        sa_column=Column(String(20), nullable=False, index=True, server_default="new"),
    )
    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False, index=True),
    )
    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False, onupdate=datetime.utcnow),
    )

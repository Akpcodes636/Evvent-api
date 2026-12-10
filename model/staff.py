from datetime import datetime
import uuid

from sqlalchemy import Column, DateTime, String, UniqueConstraint
from sqlmodel import Field, Relationship, SQLModel

from model.user import User


class EventStaff(SQLModel, table=True):
    """A user the host has allowed to check guests in at one event (and nothing else)."""

    __tablename__ = "event_staff"
    __table_args__ = (UniqueConstraint("event_id", "user_id", name="uq_event_staff_event_user"),)

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    event_id: uuid.UUID = Field(foreign_key="events.uuid", index=True)
    user_id: uuid.UUID = Field(foreign_key="users.uuid", index=True)
    added_by: uuid.UUID = Field(foreign_key="users.uuid")
    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False),
    )

    user: User = Relationship(sa_relationship_kwargs={"foreign_keys": "[EventStaff.user_id]"})


class StaffInviteStatus:
    pending = "pending"
    accepted = "accepted"
    revoked = "revoked"


class EventStaffInvite(SQLModel, table=True):
    """
    An emailed invitation to become check-in staff for one event.

    Only a SHA-256 hash of the invite token is stored; the token itself is
    only ever in the emailed link. Accepting creates the EventStaff row.
    """

    __tablename__ = "event_staff_invites"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    event_id: uuid.UUID = Field(foreign_key="events.uuid", index=True)
    email: str = Field(sa_column=Column(String(320), nullable=False, index=True))
    full_name: str = Field(max_length=200)
    token_hash: str = Field(sa_column=Column(String(64), nullable=False, unique=True))
    status: str = Field(
        default=StaffInviteStatus.pending,
        sa_column=Column(String(20), nullable=False, index=True, server_default=StaffInviteStatus.pending),
    )
    invited_by: uuid.UUID = Field(foreign_key="users.uuid")
    accepted_by: uuid.UUID | None = Field(default=None, foreign_key="users.uuid", nullable=True)
    expires_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    accepted_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False),
    )

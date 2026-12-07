from datetime import datetime
import uuid

from sqlalchemy import Column, DateTime, UniqueConstraint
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

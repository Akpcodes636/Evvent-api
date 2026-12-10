"""add event staff invites table

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-12-09 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "b8c9d0e1f2a3"
down_revision: Union[str, Sequence[str], None] = "a7b8c9d0e1f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "event_staff_invites",
        sa.Column("uuid", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("full_name", sa.String(length=200), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("invited_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("accepted_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("accepted_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.uuid"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["invited_by"], ["users.uuid"]),
        sa.ForeignKeyConstraint(["accepted_by"], ["users.uuid"]),
        sa.PrimaryKeyConstraint("uuid"),
        sa.UniqueConstraint("token_hash", name="uq_event_staff_invites_token_hash"),
    )
    op.create_index(op.f("ix_event_staff_invites_uuid"), "event_staff_invites", ["uuid"], unique=False)
    op.create_index(op.f("ix_event_staff_invites_event_id"), "event_staff_invites", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_staff_invites_email"), "event_staff_invites", ["email"], unique=False)
    op.create_index(op.f("ix_event_staff_invites_status"), "event_staff_invites", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_event_staff_invites_status"), table_name="event_staff_invites")
    op.drop_index(op.f("ix_event_staff_invites_email"), table_name="event_staff_invites")
    op.drop_index(op.f("ix_event_staff_invites_event_id"), table_name="event_staff_invites")
    op.drop_index(op.f("ix_event_staff_invites_uuid"), table_name="event_staff_invites")
    op.drop_table("event_staff_invites")

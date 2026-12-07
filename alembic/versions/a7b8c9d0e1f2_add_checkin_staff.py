"""add event staff table and orders.checked_in_by

Revision ID: a7b8c9d0e1f2
Revises: f3a4b5c6d7e8
Create Date: 2026-12-07 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, Sequence[str], None] = "f3a4b5c6d7e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "orders",
        sa.Column("checked_in_by", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_orders_checked_in_by_users", "orders", "users", ["checked_in_by"], ["uuid"]
    )

    op.create_table(
        "event_staff",
        sa.Column("uuid", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("event_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("added_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["event_id"], ["events.uuid"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.uuid"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["added_by"], ["users.uuid"]),
        sa.PrimaryKeyConstraint("uuid"),
        sa.UniqueConstraint("event_id", "user_id", name="uq_event_staff_event_user"),
    )
    op.create_index(op.f("ix_event_staff_uuid"), "event_staff", ["uuid"], unique=False)
    op.create_index(op.f("ix_event_staff_event_id"), "event_staff", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_staff_user_id"), "event_staff", ["user_id"], unique=False)


def downgrade() -> None:
    op.drop_index(op.f("ix_event_staff_user_id"), table_name="event_staff")
    op.drop_index(op.f("ix_event_staff_event_id"), table_name="event_staff")
    op.drop_index(op.f("ix_event_staff_uuid"), table_name="event_staff")
    op.drop_table("event_staff")
    op.drop_constraint("fk_orders_checked_in_by_users", "orders", type_="foreignkey")
    op.drop_column("orders", "checked_in_by")

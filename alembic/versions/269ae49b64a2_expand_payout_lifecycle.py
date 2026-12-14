
"""expand payout lifecycle

Revision ID: 269ae49b64a2
Revises: b8c9d0e1f2a3
Create Date: 2026-12-14 15:01:04.686790
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "269ae49b64a2"
down_revision: Union[str, Sequence[str], None] = "b8c9d0e1f2a3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Extend the existing PostgreSQL enum.
    # These values are additive; existing pending/paid records are preserved.
    op.execute(
        "ALTER TYPE payout_status_enum "
        "ADD VALUE IF NOT EXISTS 'approved'"
    )
    op.execute(
        "ALTER TYPE payout_status_enum "
        "ADD VALUE IF NOT EXISTS 'processing'"
    )
    op.execute(
        "ALTER TYPE payout_status_enum "
        "ADD VALUE IF NOT EXISTS 'rejected'"
    )
    op.execute(
        "ALTER TYPE payout_status_enum "
        "ADD VALUE IF NOT EXISTS 'failed'"
    )
    op.execute(
        "ALTER TYPE payout_status_enum "
        "ADD VALUE IF NOT EXISTS 'reversed'"
    )

    # Snapshot the destination bank account for each payout.
    op.add_column(
        "payouts",
        sa.Column("bank_name", sa.String(length=150), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("bank_code", sa.String(length=20), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("bank_account_number", sa.String(length=10), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("bank_account_name", sa.String(length=200), nullable=True),
    )

    # Paystack transfer information.
    op.add_column(
        "payouts",
        sa.Column("paystack_recipient_code", sa.String(length=100), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("transfer_reference", sa.String(length=200), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("transfer_code", sa.String(length=100), nullable=True),
    )

    # Approval and processing audit information.
    op.add_column(
        "payouts",
        sa.Column("approved_by", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("approved_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("processing_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("paid_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("reversed_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "payouts",
        sa.Column("failure_reason", sa.String(length=500), nullable=True),
    )

    op.create_foreign_key(
        "fk_payouts_approved_by_users",
        "payouts",
        "users",
        ["approved_by"],
        ["uuid"],
    )

    op.create_unique_constraint(
        "uq_payouts_transfer_reference",
        "payouts",
        ["transfer_reference"],
    )


def downgrade() -> None:
    # Remove the metadata added by this migration.
    op.drop_constraint(
        "uq_payouts_transfer_reference",
        "payouts",
        type_="unique",
    )
    op.drop_constraint(
        "fk_payouts_approved_by_users",
        "payouts",
        type_="foreignkey",
    )

    op.drop_column("payouts", "failure_reason")
    op.drop_column("payouts", "reversed_at")
    op.drop_column("payouts", "paid_at")
    op.drop_column("payouts", "processing_at")
    op.drop_column("payouts", "approved_at")
    op.drop_column("payouts", "approved_by")
    op.drop_column("payouts", "transfer_code")
    op.drop_column("payouts", "transfer_reference")
    op.drop_column("payouts", "paystack_recipient_code")
    op.drop_column("payouts", "bank_account_name")
    op.drop_column("payouts", "bank_account_number")
    op.drop_column("payouts", "bank_code")
    op.drop_column("payouts", "bank_name")

    # PostgreSQL enum labels are intentionally retained.
    # Removing them requires rebuilding the enum type and can be destructive.

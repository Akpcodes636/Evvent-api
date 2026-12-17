
"""add bank account verification

Revision ID: c4d5e6f7a8b9
Revises: 269ae49b64a2
Create Date: 2026-12-17
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "c4d5e6f7a8b9"
down_revision: Union[str, Sequence[str], None] = "269ae49b64a2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "bank_verification_status",
            sa.String(length=20),
            nullable=False,
            server_default="not_submitted",
        ),
    )

    op.add_column(
        "users",
        sa.Column("bank_submitted_at", sa.DateTime(), nullable=True),
    )

    op.add_column(
        "users",
        sa.Column("bank_verified_at", sa.DateTime(), nullable=True),
    )

    op.add_column(
        "users",
        sa.Column("bank_verified_by", sa.Uuid(), nullable=True),
    )

    op.add_column(
        "users",
        sa.Column(
            "bank_rejection_reason",
            sa.String(length=500),
            nullable=True,
        ),
    )

    op.create_foreign_key(
        "fk_users_bank_verified_by_users",
        "users",
        "users",
        ["bank_verified_by"],
        ["uuid"],
    )

    op.add_column(
        "payouts",
        sa.Column("bank_verified_at", sa.DateTime(), nullable=True),
    )

    op.add_column(
        "payouts",
        sa.Column("bank_verified_by", sa.Uuid(), nullable=True),
    )

    op.create_foreign_key(
        "fk_payouts_bank_verified_by_users",
        "payouts",
        "users",
        ["bank_verified_by"],
        ["uuid"],
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_payouts_bank_verified_by_users",
        "payouts",
        type_="foreignkey",
    )

    op.drop_column("payouts", "bank_verified_by")
    op.drop_column("payouts", "bank_verified_at")

    op.drop_constraint(
        "fk_users_bank_verified_by_users",
        "users",
        type_="foreignkey",
    )

    op.drop_column("users", "bank_rejection_reason")
    op.drop_column("users", "bank_verified_by")
    op.drop_column("users", "bank_verified_at")
    op.drop_column("users", "bank_submitted_at")
    op.drop_column("users", "bank_verification_status")

"""add super admin flag and confirmed bank account fields

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-11-30 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "d8e9f0a1b2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("users", sa.Column("bank_code", sa.String(length=20), nullable=True))
    op.add_column("users", sa.Column("bank_account_name", sa.String(length=200), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "bank_account_name")
    op.drop_column("users", "bank_code")
    op.drop_column("users", "is_super_admin")

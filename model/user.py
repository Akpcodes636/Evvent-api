from datetime import datetime
from enum import Enum
import uuid

from sqlalchemy import Boolean, Column, DateTime, Enum as SqlEnum, String, false
from sqlmodel import Field, SQLModel

class AccountType(str, Enum):
    individual = "individual"
    organization = "organization"
    admin = "admin"


class User(SQLModel, table=True):
    __tablename__ = "users"

    uuid: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
    )

    email: str = Field(
        sa_column=Column(
            String(320),
            unique=True,
            nullable=False,
            index=True,
        )
    )

    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)

    account_type: AccountType = Field(
        default=AccountType.individual,
        sa_column=Column(
            SqlEnum(AccountType, name="account_type_enum"),
            nullable=False,
            index=True,
        ),
    )

    is_super_admin: bool = Field(
        default=False,
        sa_column=Column(
            Boolean,
            nullable=False,
            server_default=false(),
        ),
    )

    phone: str | None = Field(default=None, max_length=32)
    organization: str | None = Field(default=None, max_length=200)

    # Bank account details
    bank_name: str | None = Field(default=None, max_length=100)
    bank_code: str | None = Field(default=None, max_length=20)
    bank_account_number: str | None = Field(default=None, max_length=34)
    bank_account_name: str | None = Field(default=None, max_length=200)

    # Bank account verification
    bank_verification_status: str = Field(
        default="not_submitted",
        max_length=20,
    )

    bank_submitted_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )

    bank_verified_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )

    bank_verified_by: uuid.UUID | None = Field(
        default=None,
        foreign_key="users.uuid",
    )

    bank_rejection_reason: str | None = Field(
        default=None,
        max_length=500,
    )

    password_hash: str = Field(
        exclude=True,
        max_length=512,
    )

    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False),
    )

    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(
            DateTime,
            nullable=False,
            onupdate=datetime.utcnow,
        ),
    )

class PasswordResetToken(SQLModel, table=True):
    __tablename__ = "password_reset_tokens"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(foreign_key="users.uuid", index=True)
    token: str = Field(index=True, unique=True, max_length=128)
    expires_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    used_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))


class RefreshToken(SQLModel, table=True):
    __tablename__ = "refresh_tokens"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(foreign_key="users.uuid", index=True)
    token_hash: str = Field(index=True, unique=True, max_length=128)
    expires_at: datetime = Field(sa_column=Column(DateTime, nullable=False))
    revoked_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    created_at: datetime = Field(default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False))


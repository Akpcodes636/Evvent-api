from datetime import datetime
from enum import Enum
import uuid

from sqlalchemy import Column, DateTime, Enum as SqlEnum, Integer, String
from sqlalchemy.dialects.postgresql import JSON
from sqlmodel import Field, Relationship, SQLModel

from model.event import Event, TicketType
from model.user import User


class OrderStatus(str, Enum):
    pending = "pending"
    completed = "completed"
    refunded = "refunded"
    cancelled = "cancelled"


class PaymentStatus(str, Enum):
    pending = "pending"
    completed = "completed"
    failed = "failed"
    refunded = "refunded"


class PayoutStatus(str, Enum):
    pending = "pending"
    approved = "approved"
    processing = "processing"
    paid = "paid"
    rejected = "rejected"
    failed = "failed"
    reversed = "reversed"

class Cart(SQLModel, table=True):
    """
    Persistent booking cart (wishlist).

    Each row represents one ticket-type selection saved by a user.
    Attendee details are stored as a JSON list so users can save progress
    and resume later. A unique constraint prevents duplicate entries for
    the same user + event + ticket type.
    """

    __tablename__ = "carts"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(foreign_key="users.uuid", index=True)
    event_id: uuid.UUID = Field(foreign_key="events.uuid", index=True)
    ticket_type_id: uuid.UUID = Field(foreign_key="ticket_types.uuid", index=True)
    quantity: int = Field(default=1, ge=1, le=10)
    # Partial or complete attendee data saved as a list of dicts.
    # Each dict mirrors AttendeeDetailCreate (full_name, email, phone).
    attendees: list | None = Field(
        default=None,
        sa_column=Column(JSON, nullable=True),
    )
    created_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False, onupdate=datetime.utcnow),
    )

    user: User = Relationship()
    event: Event = Relationship()
    ticket_type: "TicketType" = Relationship()



class AttendeeDetail(SQLModel, table=True):
    """One row per ticket in an order — captures the ticket holder's details."""

    __tablename__ = "attendee_details"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    order_id: uuid.UUID = Field(foreign_key="orders.uuid", index=True)
    ticket_index: int = Field(
        sa_column=Column(Integer, nullable=False),
        description="1-based position of this ticket within the order",
    )
    first_name: str = Field(max_length=100)
    last_name: str = Field(max_length=100)
    email: str = Field(sa_column=Column(String(320), nullable=False))
    phone: str = Field(max_length=32)

    order: "Order" = Relationship(back_populates="attendees")

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()


class Order(SQLModel, table=True):
    __tablename__ = "orders"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    user_id: uuid.UUID = Field(foreign_key="users.uuid", index=True)
    event_id: uuid.UUID = Field(foreign_key="events.uuid", index=True)
    ticket_type_id: uuid.UUID = Field(foreign_key="ticket_types.uuid", index=True)
    quantity: int = Field(gt=0)
    total_amount: int = Field(ge=0)
    is_free: bool = Field(default=False)
    status: OrderStatus = Field(
        default=OrderStatus.pending,
        sa_column=Column(SqlEnum(OrderStatus, name="order_status_enum"), nullable=False, index=True),
    )
    paystack_reference: str | None = Field(
        default=None,
        sa_column=Column(String(200), nullable=True, unique=True),
    )
    checked_in: bool = Field(default=False, sa_column=Column("checked_in", nullable=False, server_default="false"))
    checked_in_at: datetime | None = Field(default=None, sa_column=Column(DateTime, nullable=True))
    # Who scanned / checked the guest in (host, admin or check-in staff)
    checked_in_by: uuid.UUID | None = Field(default=None, foreign_key="users.uuid", nullable=True)
    created_at: datetime = Field(default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False))
    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False, onupdate=datetime.utcnow),
    )

    # foreign_keys is needed because checked_in_by also points at users
    user: User = Relationship(sa_relationship_kwargs={"foreign_keys": "[Order.user_id]"})
    event: Event = Relationship()
    ticket_type: TicketType = Relationship()
    payment: "Payment" = Relationship(back_populates="order")
    attendees: list[AttendeeDetail] = Relationship(back_populates="order")


class Payment(SQLModel, table=True):
    __tablename__ = "payments"

    uuid: uuid.UUID = Field(default_factory=uuid.uuid4, primary_key=True, index=True)
    order_id: uuid.UUID = Field(foreign_key="orders.uuid", unique=True, index=True)
    amount: int = Field(ge=0)
    # 5% admin commission in kobo (0 for free orders)
    admin_commission: int = Field(default=0, ge=0)
    status: PaymentStatus = Field(
        default=PaymentStatus.pending,
        sa_column=Column(SqlEnum(PaymentStatus, name="payment_status_enum"), nullable=False, index=True),
    )
    provider: str = Field(default="manual", max_length=50)
    reference: str | None = Field(default=None, sa_column=Column(String(200), nullable=True))
    created_at: datetime = Field(default_factory=datetime.utcnow, sa_column=Column(DateTime, nullable=False))
    updated_at: datetime = Field(
        default_factory=datetime.utcnow,
        sa_column=Column(DateTime, nullable=False, onupdate=datetime.utcnow),
    )

    order: Order = Relationship(back_populates="payment")



class Payout(SQLModel, table=True):
    __tablename__ = "payouts"

    uuid: uuid.UUID = Field(
        default_factory=uuid.uuid4,
        primary_key=True,
        index=True,
    )
    organizer_id: uuid.UUID = Field(
        foreign_key="users.uuid",
        index=True,
    )
    event_id: uuid.UUID | None = Field(
        default=None,
        foreign_key="events.uuid",
        index=True,
    )

    # All amounts are stored in integer kobo.
    amount: int = Field(ge=0)

    status: PayoutStatus = Field(
        default=PayoutStatus.pending,
        sa_column=Column(
            SqlEnum(PayoutStatus, name="payout_status_enum"),
            nullable=False,
            index=True,
        ),
    )

       # Bank account snapshot at payout request time.
    bank_name: str | None = Field(
        default=None,
        sa_column=Column(String(150), nullable=True),
    )
    bank_code: str | None = Field(
        default=None,
        sa_column=Column(String(20), nullable=True),
    )
    bank_account_number: str | None = Field(
        default=None,
        sa_column=Column(String(10), nullable=True),
    )
    bank_account_name: str | None = Field(
        default=None,
        sa_column=Column(String(200), nullable=True),
    )

    # Bank verification evidence captured when payout is requested.
    bank_verified_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )
    bank_verified_by: uuid.UUID | None = Field(
        default=None,
        foreign_key="users.uuid",
    )

    # Paystack transfer information.
    # Paystack transfer information.
    paystack_recipient_code: str | None = Field(
        default=None,
        sa_column=Column(String(100), nullable=True),
    )
    transfer_reference: str | None = Field(
        default=None,
        sa_column=Column(String(200), nullable=True, unique=True),
    )
    transfer_code: str | None = Field(
        default=None,
        sa_column=Column(String(100), nullable=True),
    )

    # Approval and processing audit information.
    approved_by: uuid.UUID | None = Field(
        default=None,
        foreign_key="users.uuid",
    )
    approved_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )
    processing_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )
    paid_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )
    reversed_at: datetime | None = Field(
        default=None,
        sa_column=Column(DateTime, nullable=True),
    )
    failure_reason: str | None = Field(
        default=None,
        sa_column=Column(String(500), nullable=True),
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

    organizer: User = Relationship(
        sa_relationship_kwargs={
           "foreign_keys": "[Payout.organizer_id]",
         }
    )
    event: Event | None = Relationship()

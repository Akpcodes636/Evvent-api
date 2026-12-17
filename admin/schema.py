from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from booking.schema import AttendeeDetailResponse
from model.booking import OrderStatus, PayoutStatus
from model.event import EventStatus
from model.user import AccountType
from utils.money import NairaIn, NairaOut


class DashboardStats(BaseModel):
    total_events: int
    active_events: int
    upcoming_events: int
    total_tickets_sold: int
    total_revenue: NairaOut


class OrderStats(BaseModel):
    total_orders: int
    pending_orders: int
    completed_orders: int
    refunded_orders: int
    free_orders: int


class OrderListItem(BaseModel):
    order_id: UUID
    event: str
    buyer: str
    tickets: int
    total: NairaOut
    type: str
    status: OrderStatus
    date: datetime


class AdminOrderListItem(OrderListItem):
    """An order plus the attendees the buyer bought tickets for."""

    attendees: list[AttendeeDetailResponse]


class OrganizerPayoutRequest(BaseModel):
    amount: NairaIn = Field(gt=0)

class FinanceStats(BaseModel):
    total_revenue: NairaOut
    available_balance: NairaOut
    pending: NairaOut
    total_events: int


class PayoutListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    date: datetime
    event: str | None = None
    amount: NairaOut
    status: PayoutStatus
    type: str = "payout"


# class PayoutCreate(BaseModel):
#     host_id: UUID
#     event_id: UUID | None = None
#     amount: NairaIn = Field(gt=0)


# class PayoutStatusUpdate(BaseModel):
#     status: PayoutStatus


class PayoutRejectionRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)

class HostListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    first_name: str
    last_name: str
    email: str
    phone: str | None
    account_type: AccountType
    organization: str | None
    created_at: datetime

    # Bank verification state (so admins can review payout eligibility)
    bank_name: str | None = None
    bank_account_number: str | None = None
    bank_account_name: str | None = None
    bank_verification_status: str = "not_submitted"
    bank_submitted_at: datetime | None = None
    bank_verified_at: datetime | None = None
    bank_rejection_reason: str | None = None


class BankVerificationItem(BaseModel):
    """An organizer's bank account awaiting (or holding) admin verification."""

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    first_name: str
    last_name: str
    email: str
    organization: str | None = None
    bank_name: str | None = None
    bank_code: str | None = None
    bank_account_number: str | None = None
    bank_account_name: str | None = None
    bank_verification_status: str = "not_submitted"
    bank_submitted_at: datetime | None = None
    bank_verified_at: datetime | None = None
    bank_rejection_reason: str | None = None


class BankRejectionRequest(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class HostUpdate(BaseModel):
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)
    email: str | None = None
    phone: str | None = Field(default=None, min_length=1, max_length=32)
    organization: str | None = Field(default=None, max_length=200)


class AdminEventListItem(BaseModel):
    uuid: UUID
    title: str
    date: datetime
    status: EventStatus
    tickets_sold: int
    featured: bool

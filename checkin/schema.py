from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field, model_validator

from event.schema import CheckinAttendee
from model.booking import OrderStatus


class ScanResult(str, Enum):
    checked_in = "checked_in"                  # green: let them in
    already_checked_in = "already_checked_in"  # amber: used before (see checked_in_at)
    wrong_event = "wrong_event"                # red: ticket is for another event
    cancelled = "cancelled"                    # red: refunded / cancelled booking
    not_paid = "not_paid"                      # red: booking still awaiting payment
    invalid = "invalid"                        # red: not a ticket we know


SCAN_COLOR = {
    ScanResult.checked_in: "green",
    ScanResult.already_checked_in: "amber",
}


class CheckinGuest(BaseModel):
    """One booking (order) as seen at the door."""

    order_id: UUID
    order_ref: str
    buyer_name: str
    buyer_email: str
    ticket_type: str
    quantity: int
    status: OrderStatus
    checked_in: bool
    checked_in_at: datetime | None
    checked_in_by: str | None = Field(description="Name of who checked them in")
    booked_at: datetime
    attendees: list[CheckinAttendee]


class ScanRequest(BaseModel):
    code: str = Field(
        min_length=1,
        max_length=500,
        description="What the scanner read (the order ID in the QR code), or a typed 8-character order ref.",
        examples=["c6ed8824-e4ca-44f4-9587-b284eaf128af", "C6ED8824"],
    )


class ManualCheckinRequest(BaseModel):
    order_id: UUID | None = Field(default=None, description="From the guest list")
    order_ref: str | None = Field(default=None, max_length=36, description="Typed by hand, e.g. C6ED8824")

    @model_validator(mode="after")
    def _one_of(self):
        if not self.order_id and not (self.order_ref or "").strip():
            raise ValueError("Provide order_id or order_ref")
        return self


class ScanResponse(BaseModel):
    result: ScanResult
    color: str = Field(description="green, amber or red, for the scanner screen")
    message: str
    guest: CheckinGuest | None = Field(
        default=None, description="Not included for invalid or wrong_event tickets"
    )


class GuestListPage(BaseModel):
    items: list[CheckinGuest]
    total: int
    limit: int
    offset: int


class GuestFilter(str, Enum):
    checked_in = "checked_in"
    not_checked_in = "not_checked_in"


class CheckinStats(BaseModel):
    tickets_checked_in: int
    tickets_total: int
    orders_checked_in: int
    orders_total: int
    percent: float = Field(description="Tickets checked in, 0-100")


class StaffMember(BaseModel):
    user_id: UUID
    full_name: str
    email: str
    added_at: datetime


class StaffEvent(BaseModel):
    event_id: UUID
    title: str
    event_date: datetime | None
    location: str | None


# ---------------------------------------------------------------------------
# Staff invites
# ---------------------------------------------------------------------------

class StaffInviteCreate(BaseModel):
    full_name: str = Field(min_length=1, max_length=200, examples=["Ada Obi"])
    email: EmailStr = Field(examples=["ada@example.com"])


class StaffInvite(BaseModel):
    """A pending invite, as the host sees it."""

    uuid: UUID
    full_name: str
    email: str
    status: str
    expires_at: datetime
    created_at: datetime


class StaffInvitePreview(BaseModel):
    """What the invite page shows before the person accepts."""

    event_id: UUID
    event_title: str
    event_date: datetime | None
    location: str | None
    image_url: str | None
    invited_by: str
    full_name: str
    email: str
    expires_at: datetime

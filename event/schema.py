
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, computed_field

from model.booking import OrderStatus
from model.event import EventStatus, EventType
from utils.money import NairaIn, NairaOut


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------


class CategoryCreate(BaseModel):
    name: str = Field(
        min_length=1,
        max_length=100,
        examples=["Music"],
    )


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    name: str
    created_at: datetime


# ---------------------------------------------------------------------------
# Ticket Types
# ---------------------------------------------------------------------------

class TicketTypeCreate(BaseModel):
    name: str = Field(
        max_length=100,
        examples=["VIP", "Regular", "Early Bird", "Free"],
        description="Ticket tier name",
    )
    price: NairaIn = Field(
        ge=0,
        description="Price in naira (e.g. 5000 for ₦5,000). Set 0 for free tickets.",
        examples=[5000, 1000, 0],
    )
    total_quantity: int = Field(
        gt=0,
        description="Total number of tickets available for this tier",
        examples=[50, 200, 100],
    )


class TicketTypeUpdate(BaseModel):
    name: str | None = Field(
        default=None,
        max_length=100,
    )
    price: NairaIn | None = Field(
        default=None,
        ge=0,
    )
    total_quantity: int | None = Field(
        default=None,
        gt=0,
    )


class TicketTypeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    name: str
    price: NairaOut
    total_quantity: int
    sold_quantity: int

    @computed_field
    @property
    def available_quantity(self) -> int:
        return self.total_quantity - self.sold_quantity


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

class EventCreate(BaseModel):
    title: str = Field(
        min_length=1,
        max_length=200,
    )
    host_name: str = Field(
        min_length=1,
        max_length=200,
    )
    host_phone: str | None = Field(
        default=None,
        min_length=7,
        max_length=32,
        pattern=r"^\+?[0-9][0-9\s\-()]{5,30}$",
        description="Organizer contact number shown to attendees at checkout",
        examples=["+2348012345678"],
    )
    description: str = Field(
        min_length=1,
    )
    location: str = Field(
        min_length=1,
        max_length=255,
    )
    event_date: datetime
    duration: str = Field(
        min_length=1,
        max_length=100,
    )
    event_type: EventType

    # Set to True to promote this event as featured.
    # When True, the create response will include a Paystack payment URL.
    # The event is created as a draft and will be published automatically
    # once the feature fee payment is confirmed.
    featured: bool = Field(default=False)

    category_ids: list[UUID] = Field(
        default_factory=list,
    )

    ticket_types: list[TicketTypeCreate] = Field(
        min_length=1,
        description="At least one ticket tier is required.",
        examples=[
            [
                {
                    "name": "VIP",
                    "price": 5000,
                    "total_quantity": 50,
                },
                {
                    "name": "Regular",
                    "price": 1500,
                    "total_quantity": 200,
                },
                {
                    "name": "Early Bird",
                    "price": 1000,
                    "total_quantity": 100,
                },
            ]
        ],
    )


class EventUpdate(BaseModel):
    title: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )
    host_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=200,
    )
    host_phone: str | None = Field(
        default=None,
        min_length=7,
        max_length=32,
        pattern=r"^\+?[0-9][0-9\s\-()]{5,30}$",
        description="Organizer contact number shown to attendees at checkout",
        examples=["+2348012345678"],
    )
    description: str | None = Field(
        default=None,
        min_length=1,
    )
    location: str | None = Field(
        default=None,
        min_length=1,
        max_length=255,
    )
    event_date: datetime | None = None
    duration: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
    )
    event_type: EventType | None = None
    status: EventStatus | None = None
    category_ids: list[UUID] | None = None


class FeatureEventRequest(BaseModel):
    featured: bool


# ---------------------------------------------------------------------------
# Organizer
# ---------------------------------------------------------------------------

class EventOrganizerSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    first_name: str
    last_name: str
    organization: str | None = None


# ---------------------------------------------------------------------------
# Event Responses
# ---------------------------------------------------------------------------

class EventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    title: str
    host_name: str
    host_phone: str | None = None
    description: str
    location: str
    event_date: datetime
    duration: str
    event_type: EventType
    status: EventStatus
    featured: bool

    # Cloudinary URL for the event's single cover image
    image_url: str

    organizer: EventOrganizerSummary

    categories: list[CategoryResponse] = Field(
        default_factory=list,
    )

    ticket_types: list[TicketTypeResponse] = Field(
        default_factory=list,
    )

    created_at: datetime
    updated_at: datetime


class EventListItem(BaseModel):
    """
    Public event listing card.
    Contains the event's single Cloudinary cover image.
    """

    model_config = ConfigDict(from_attributes=True)

    uuid: UUID
    title: str
    description: str
    location: str
    event_date: datetime
    duration: str
    event_type: EventType
    status: EventStatus
    featured: bool
    tickets_sold: int
    total_available: int

    # Cloudinary URL for the event's single cover image
    image_url: str


class EventCreateResponse(BaseModel):
    """
    Returned after creating an event.

    When the event was requested to be featured, ``requires_featured_payment``
    will be True and ``featured_payment_url`` will contain the Paystack
    checkout URL the organizer must visit to complete the feature fee payment.
    Once payment is confirmed the event is automatically published and marked
    as featured.  Until then the event remains in draft status.

    When ``featured=False`` in the create request, ``requires_featured_payment``
    is False and the event is created as a draft ready to be published via
    ``POST /events/{event_id}/publish``.
    """

    event: EventResponse
    requires_featured_payment: bool = False
    featured_payment_url: str | None = None
    featured_payment_reference: str | None = None


class FeaturePaymentInitResponse(BaseModel):
    """Returned by POST /events/{event_id}/feature/pay for existing events."""

    event_id: UUID
    authorization_url: str
    reference: str
    amount: NairaOut


# ---------------------------------------------------------------------------
# Organizer order views
# ---------------------------------------------------------------------------

class OrganizerOrderItem(BaseModel):
    """One row in the organizer's orders table."""

    order_id: str            # e.g. #EVT-A1B2C3D4
    event: str               # event title
    buyer: str               # buyer full name
    tickets: int             # quantity
    total: str               # formatted e.g. "₦20,000" or "₦0"
    type: str                # "Paid" | "Free"
    status: OrderStatus
    date: datetime


# ---------------------------------------------------------------------------
# Check-in
# ---------------------------------------------------------------------------

class CheckinAttendee(BaseModel):
    """Single attendee within an event check-in list row."""

    uuid: UUID
    ticket_index: int
    full_name: str
    email: str
    phone: str


class EventAttendeeItem(BaseModel):
    """One row in the admin/organizer check-in list for an event."""

    order_id: UUID
    order_ref: str           # short 8-char ref shown on ticket
    buyer_name: str
    buyer_email: str
    ticket_type: str
    quantity: int
    total_amount: NairaOut
    status: OrderStatus
    checked_in: bool
    checked_in_at: datetime | None
    booked_at: datetime
    attendees: list[CheckinAttendee]


class CheckinRequest(BaseModel):
    order_id: UUID


class CheckinResponse(BaseModel):
    order_id: UUID
    checked_in: bool
    checked_in_at: datetime | None
    message: str

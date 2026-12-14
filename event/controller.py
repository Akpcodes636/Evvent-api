
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import ValidationError
from sqlmodel import Session

from auth.dependencies import get_current_user, require_roles
from database.session import get_session
from event.schema import (
    CategoryCreate,
    CategoryResponse,
    CheckinRequest,
    CheckinResponse,
    EventAttendeeItem,
    EventCreate,
    EventCreateResponse,
    EventListItem,
    EventResponse,
    EventUpdate,
    FeatureEventRequest,
    FeaturePaymentInitResponse,
    OrganizerOrderItem,
    TicketTypeUpdate,
)
from event.services import (
    checkin_order,
    create_category,
    create_event,
    delete_event,
    ensure_event_access,
    feature_event,
    get_event,
    get_ticket_type,
    initialize_feature_payment,
    list_categories,
    list_event_attendees,
    list_event_orders,
    list_events_paginated,
    publish_event,
    recommend_events_for_user,
    update_event,
    update_ticket_type,
)
from logger import logger
from model.event import EventStatus, EventType
from model.user import AccountType, User
from utils.cloudinary import upload_image
from utils.pagination import Page, PageNum, PageSize


router = APIRouter(
    prefix="/events",
    tags=["Events"],
)

categories_router = APIRouter(
    prefix="/categories",
    tags=["Categories"],
)


def _to_list_item(event) -> EventListItem:
    return EventListItem(
        uuid=event.uuid,
        title=event.title,
        description=event.description,
        location=event.location,
        event_date=event.event_date,
        duration=event.duration,
        event_type=event.event_type,
        status=event.status,
        featured=event.featured,
        tickets_sold=sum(t.sold_quantity for t in event.ticket_types),
        total_available=sum(
            t.total_quantity - t.sold_quantity for t in event.ticket_types
        ),
        image_url=event.image_url,
    )


# ---------------------------------------------------------------------------
# Categories
# ---------------------------------------------------------------------------

@categories_router.get(
    "/",
    response_model=list[CategoryResponse],
)
def get_categories(
    session: Session = Depends(get_session),
) -> list[CategoryResponse]:

    categories = list_categories(session)

    return [
        CategoryResponse.model_validate(category)
        for category in categories
    ]


@categories_router.post(
    "/",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_category(
    data: CategoryCreate,
    session: Session = Depends(get_session),
    _: User = Depends(
        require_roles(
            AccountType.admin,
            AccountType.individual,
            AccountType.organization,
        )
    ),
) -> CategoryResponse:

    category = create_category(
        session,
        name=data.name,
    )

    return CategoryResponse.model_validate(category)


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

@router.post(
    "/",
    response_model=EventCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_event_endpoint(
    data: Annotated[
        str,
        Form(description="EventCreate JSON payload"),
    ],
    image: Annotated[
        UploadFile,
        File(description="Event cover image"),
    ],
    session: Session = Depends(get_session),
    current_user: User = Depends(
        require_roles(
            AccountType.admin,
            AccountType.individual,
            AccountType.organization,
        )
    ),
) -> EventCreateResponse:

    # Validate the JSON event data
    try:
        event_data = EventCreate.model_validate_json(data)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=exc.errors(),
        )

    # Create the event first so we have its UUID
    event = create_event(
        session,
        host=current_user,
        data=event_data,
    )

    # Upload the single event image to Cloudinary
    cloudinary_url = await upload_image(
        image.file,
        folder=f"events/{event.uuid}",
    )

    # Store the Cloudinary URL directly on the event
    event.image_url = cloudinary_url

    session.add(event)
    session.commit()
    session.refresh(event)

    logger.info(
        "Host %s created event %s",
        current_user.uuid,
        event.uuid,
    )

    event_response = EventResponse.model_validate(event)

    # If the organizer wants this event featured, initialise the feature payment
    if event_data.featured:
        payment_info = initialize_feature_payment(session, event, current_user)
        return EventCreateResponse(
            event=event_response,
            requires_featured_payment=True,
            featured_payment_url=payment_info["authorization_url"],
            featured_payment_reference=payment_info["reference"],
        )

    return EventCreateResponse(event=event_response)


@router.get(
    "/",
    response_model=Page[EventListItem],
)
def list_events_endpoint(
    location: str | None = None,
    category_id: UUID | None = None,
    search: str | None = None,
    event_type: EventType | None = None,
    featured: bool | None = None,
    page: int = PageNum,
    page_size: int = PageSize,
    session: Session = Depends(get_session),
) -> Page[EventListItem]:

    events, total = list_events_paginated(
        session,
        page_num=page,
        page_size=page_size,
        location=location,
        category_id=category_id,
        search=search,
        event_type=event_type,
        status=EventStatus.published,
        featured=featured,
    )

    return Page.build(
        [_to_list_item(event) for event in events],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/recommended",
    response_model=list[EventListItem],
)
def list_recommended_events_endpoint(
    limit: int = Query(default=20, ge=1, le=50),
    current_user: User = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> list[EventListItem]:
    """
    Personalised upcoming events for the authenticated user, ranked by the
    categories, organizers and locations of events they bought tickets for.

    Past events, events the user already has tickets for, sold-out events and
    the user's own events are excluded automatically.
    """

    events = recommend_events_for_user(
        session,
        current_user,
        limit=limit,
    )

    return [
        _to_list_item(event)
        for event in events
    ]


@router.get(
    "/me",
    response_model=Page[EventListItem],
)
def list_my_events_endpoint(
    page: int = PageNum,
    page_size: int = PageSize,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> Page[EventListItem]:
    """Return events owned by the authenticated user (all statuses), one page at a time."""

    events, total = list_events_paginated(
        session,
        page_num=page,
        page_size=page_size,
        host_id=current_user.uuid,
    )

    return Page.build(
        [_to_list_item(event) for event in events],
        total=total,
        page=page,
        page_size=page_size,
    )


@router.get(
    "/{event_id}",
    response_model=EventResponse,
)
def get_event_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
) -> EventResponse:

    event = get_event(
        session,
        event_id,
    )

    return EventResponse.model_validate(event)


# ---------------------------------------------------------------------------
# Event updates
# ---------------------------------------------------------------------------

@router.patch(
    "/{event_id}",
    response_model=EventResponse,
)
def update_event_endpoint(
    event_id: UUID,
    data: EventUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EventResponse:

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    event = update_event(
        session,
        event,
        data,
    )

    logger.info(
        "User %s updated event %s",
        current_user.uuid,
        event.uuid,
    )

    return EventResponse.model_validate(event)


@router.post(
    "/{event_id}/publish",
    response_model=EventResponse,
)
def publish_event_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EventResponse:
    """Make an event live so it appears in the public listing."""

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    event = publish_event(
        session,
        event,
    )

    logger.info(
        "User %s published event %s",
        current_user.uuid,
        event.uuid,
    )

    return EventResponse.model_validate(event)


@router.delete(
    "/{event_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_event_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> None:

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    delete_event(
        session,
        event,
    )

    logger.info(
        "User %s deleted event %s",
        current_user.uuid,
        event_id,
    )


# ---------------------------------------------------------------------------
# Event featuring
# ---------------------------------------------------------------------------

@router.patch(
    "/{event_id}/feature",
    response_model=EventResponse,
)
def feature_event_endpoint(
    event_id: UUID,
    data: FeatureEventRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EventResponse:

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    event = feature_event(
        session,
        event,
        featured=data.featured,
    )

    logger.info(
        "User %s set event %s featured=%s",
        current_user.uuid,
        event.uuid,
        data.featured,
    )

    return EventResponse.model_validate(event)


@router.post(
    "/{event_id}/feature/pay",
    response_model=FeaturePaymentInitResponse,
)
def pay_to_feature_event_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> FeaturePaymentInitResponse:
    """
    Initiate a Paystack payment to feature an existing event.

    The event must belong to the authenticated user (or user must be admin).
    Returns a Paystack authorization_url the frontend should redirect the
    organizer to.  Once payment is confirmed the event is published and marked
    as featured automatically via the Paystack webhook.
    """

    event = get_event(session, event_id)

    ensure_event_access(event, current_user)

    payment_info = initialize_feature_payment(session, event, current_user)

    logger.info(
        "User %s initiated feature payment for event %s",
        current_user.uuid,
        event.uuid,
    )

    return FeaturePaymentInitResponse(
        event_id=payment_info["event_id"],
        authorization_url=payment_info["authorization_url"],
        reference=payment_info["reference"],
        amount=payment_info["amount"],
    )


# ---------------------------------------------------------------------------
# Event cover image
# ---------------------------------------------------------------------------

@router.patch(
    "/{event_id}/image",
    response_model=EventResponse,
)
async def update_event_image(
    event_id: UUID,
    image: Annotated[
        UploadFile,
        File(description="New event cover image"),
    ],
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EventResponse:

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    # Upload the replacement image to Cloudinary
    cloudinary_url = await upload_image(
        image.file,
        folder=f"events/{event.uuid}",
    )

    # Replace the stored URL
    event.image_url = cloudinary_url

    session.add(event)
    session.commit()
    session.refresh(event)

    logger.info(
        "User %s updated image for event %s",
        current_user.uuid,
        event_id,
    )

    return EventResponse.model_validate(event)


# ---------------------------------------------------------------------------
# Ticket types
# ---------------------------------------------------------------------------

@router.patch(
    "/{event_id}/ticket-types/{ticket_type_id}",
    response_model=EventResponse,
)
def update_ticket_type_endpoint(
    event_id: UUID,
    ticket_type_id: UUID,
    data: TicketTypeUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> EventResponse:

    event = get_event(
        session,
        event_id,
    )

    ensure_event_access(
        event,
        current_user,
    )

    ticket_type = get_ticket_type(
        session,
        event,
        ticket_type_id,
    )

    update_ticket_type(
        session,
        ticket_type,
        data,
    )

    session.refresh(event)

    logger.info(
        "User %s updated ticket type %s for event %s",
        current_user.uuid,
        ticket_type_id,
        event_id,
    )

    return EventResponse.model_validate(event)


# ---------------------------------------------------------------------------
# Organizer orders
# ---------------------------------------------------------------------------

@router.get(
    "/{event_id}/orders",
    response_model=list[OrganizerOrderItem],
)
def list_event_orders_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[OrganizerOrderItem]:
    """Return all orders for the given event. Accessible by the event organizer or an admin."""
    event = get_event(session, event_id)
    ensure_event_access(event, current_user)

    orders = list_event_orders(session, event)

    return [
        OrganizerOrderItem(
            order_id=f"#EVT-{str(order.uuid).upper()[:8]}",
            event=order.event.title,
            buyer=f"{order.user.first_name} {order.user.last_name}".strip(),
            tickets=order.quantity,
            total=f"₦{order.total_amount / 100:,.2f}" if order.total_amount else "₦0",
            type="Free" if order.is_free else "Paid",
            status=order.status,
            date=order.created_at,
        )
        for order in orders
    ]


# ---------------------------------------------------------------------------
# Check-in
# ---------------------------------------------------------------------------

@router.get(
    "/{event_id}/attendees",
    response_model=list[EventAttendeeItem],
)
def list_event_attendees_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[EventAttendeeItem]:
    """
    Return all checked-in and pending attendees for an event.
    Only the event organizer or an admin can access this.
    """
    return list_event_attendees(session, current_user, event_id)


@router.post(
    "/{event_id}/checkin",
    response_model=CheckinResponse,
)
def checkin_endpoint(
    event_id: UUID,
    data: CheckinRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> CheckinResponse:
    """
    Check in an attendee by scanning their QR code.

    The QR code encodes the order UUID — pass it as ``order_id``.
    Returns 409 if the ticket has already been scanned.
    """
    order = checkin_order(session, current_user, event_id, data.order_id)
    logger.info(
        "User %s checked in order %s for event %s",
        current_user.uuid,
        order.uuid,
        event_id,
    )
    return CheckinResponse(
        order_id=order.uuid,
        checked_in=order.checked_in,
        checked_in_at=order.checked_in_at,
        message="Checked in successfully",
    )

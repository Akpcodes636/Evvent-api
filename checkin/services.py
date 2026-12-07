"""
Door check-in: scanning, manual check-in, undo, guest list, stats, staff.

A "ticket" here is a booking (Order): the QR code in the confirmation
email holds the order ID, and the 8-character order ref shown under it is
the first 8 characters of that ID, so staff can type it in instead.
"""
import re
from datetime import datetime
from uuid import UUID

from sqlalchemy import String, cast, exists, or_, update
from sqlalchemy.orm import selectinload
from sqlmodel import Session, func, select

from checkin.schema import (
    SCAN_COLOR,
    CheckinGuest,
    CheckinStats,
    GuestFilter,
    ScanResponse,
    ScanResult,
    StaffEvent,
    StaffMember,
)
from core.exceptions import AppError
from event.schema import CheckinAttendee
from event.services import ensure_event_access, get_event
from model.booking import AttendeeDetail, Order, OrderStatus
from model.event import Event
from model.staff import EventStaff
from model.user import AccountType, User

_UUID_RE = re.compile(r"[0-9a-fA-F]{8}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{4}-?[0-9a-fA-F]{12}")
_REF_RE = re.compile(r"^[0-9a-fA-F]{8}$")


def order_ref(order: Order) -> str:
    return str(order.uuid).upper()[:8]


# ---------------------------------------------------------------------------
# Access
# ---------------------------------------------------------------------------

def is_event_staff(session: Session, event_id: UUID, user_id: UUID) -> bool:
    return session.exec(
        select(EventStaff.uuid).where(EventStaff.event_id == event_id, EventStaff.user_id == user_id)
    ).first() is not None


def ensure_checkin_access(session: Session, event: Event, user: User) -> None:
    """Host, admin, or check-in staff added for this event."""
    try:
        ensure_event_access(event, user)
        return
    except AppError:
        if is_event_staff(session, event.uuid, user.uuid):
            return
        raise


def _event_for_checkin(session: Session, actor: User, event_id: UUID) -> Event:
    event = get_event(session, event_id)
    ensure_checkin_access(session, event, actor)
    return event


# ---------------------------------------------------------------------------
# Looking up a ticket
# ---------------------------------------------------------------------------

def _find_by_ref(session: Session, ref: str, event_id: UUID) -> Order | None:
    """Order whose ID starts with ``ref``; prefers a match in this event."""
    ref = ref.lower()
    matches = list(
        session.exec(select(Order).where(cast(Order.uuid, String).ilike(f"{ref}%")).limit(10)).all()
    )
    for order in matches:
        if order.event_id == event_id:
            return order
    return matches[0] if matches else None


def find_order_by_code(session: Session, code: str, event_id: UUID) -> Order | None:
    """
    Accepts what a scanner reads (the order UUID, possibly inside a URL)
    or a typed order ref like ``C6ED8824``.
    """
    code = (code or "").strip()
    match = _UUID_RE.search(code)
    if match:
        try:
            return session.get(Order, UUID(match.group(0)))
        except ValueError:
            return None
    compact = code.replace("-", "").replace(" ", "")
    if _REF_RE.match(compact):
        return _find_by_ref(session, compact, event_id)
    return None


# ---------------------------------------------------------------------------
# Guest rows
# ---------------------------------------------------------------------------

def _guest(session: Session, order: Order) -> CheckinGuest:
    buyer = order.user
    checker = session.get(User, order.checked_in_by) if order.checked_in_by else None
    return CheckinGuest(
        order_id=order.uuid,
        order_ref=order_ref(order),
        buyer_name=f"{buyer.first_name} {buyer.last_name}".strip(),
        buyer_email=buyer.email,
        ticket_type=order.ticket_type.name,
        quantity=order.quantity,
        status=order.status,
        checked_in=order.checked_in,
        checked_in_at=order.checked_in_at,
        checked_in_by=f"{checker.first_name} {checker.last_name}".strip() if checker else None,
        booked_at=order.created_at,
        attendees=[
            CheckinAttendee(
                uuid=a.uuid,
                ticket_index=a.ticket_index,
                full_name=a.full_name,
                email=a.email,
                phone=a.phone,
            )
            for a in sorted(order.attendees, key=lambda a: a.ticket_index)
        ],
    )


def _response(result: ScanResult, message: str, guest: CheckinGuest | None = None) -> ScanResponse:
    return ScanResponse(result=result, color=SCAN_COLOR.get(result, "red"), message=message, guest=guest)


# ---------------------------------------------------------------------------
# Check in / undo
# ---------------------------------------------------------------------------

def _check_in(session: Session, actor: User, event: Event, order: Order | None) -> ScanResponse:
    if order is None:
        return _response(ScanResult.invalid, "Ticket not recognised")
    if order.event_id != event.uuid:
        return _response(ScanResult.wrong_event, "This ticket is for a different event")
    if order.status in (OrderStatus.cancelled, OrderStatus.refunded):
        return _response(
            ScanResult.cancelled, f"This booking was {order.status.value}", _guest(session, order)
        )
    if order.status != OrderStatus.completed:
        return _response(ScanResult.not_paid, "This booking hasn't been paid for", _guest(session, order))

    # Only one scanner can win, even if two staff scan the same ticket at once
    now = datetime.utcnow()
    result = session.execute(
        update(Order)
        .where(Order.uuid == order.uuid, Order.checked_in.is_(False))
        .values(checked_in=True, checked_in_at=now, checked_in_by=actor.uuid, updated_at=now)
    )
    session.commit()
    session.refresh(order)

    guest = _guest(session, order)
    if result.rowcount == 0:
        when = order.checked_in_at.strftime("%H:%M") if order.checked_in_at else "earlier"
        who = f" by {guest.checked_in_by}" if guest.checked_in_by else ""
        return _response(ScanResult.already_checked_in, f"Already checked in at {when}{who}", guest)

    people = "guest" if order.quantity == 1 else "guests"
    return _response(ScanResult.checked_in, f"Checked in: {order.quantity} {people}", guest)


def scan_ticket(session: Session, actor: User, event_id: UUID, code: str) -> ScanResponse:
    event = _event_for_checkin(session, actor, event_id)
    return _check_in(session, actor, event, find_order_by_code(session, code, event_id))


def manual_checkin(
    session: Session, actor: User, event_id: UUID, *, order_id: UUID | None, order_ref_value: str | None
) -> ScanResponse:
    event = _event_for_checkin(session, actor, event_id)
    order = (
        session.get(Order, order_id)
        if order_id
        else find_order_by_code(session, order_ref_value or "", event_id)
    )
    return _check_in(session, actor, event, order)


def undo_checkin(session: Session, actor: User, event_id: UUID, order_id: UUID) -> CheckinGuest:
    _event_for_checkin(session, actor, event_id)
    order = session.get(Order, order_id)
    if not order or order.event_id != event_id:
        raise AppError("Booking not found for this event", status_code=404)
    if not order.checked_in:
        raise AppError("This booking isn't checked in", status_code=400)

    order.checked_in = False
    order.checked_in_at = None
    order.checked_in_by = None
    order.updated_at = datetime.utcnow()
    session.add(order)
    session.commit()
    session.refresh(order)
    return _guest(session, order)


# ---------------------------------------------------------------------------
# Guest list and stats
# ---------------------------------------------------------------------------

def list_guests(
    session: Session,
    actor: User,
    event_id: UUID,
    *,
    q: str | None = None,
    status: GuestFilter | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[CheckinGuest], int]:
    """Paid bookings for the event. ``q`` matches buyer/attendee name or email, or the order ref."""
    _event_for_checkin(session, actor, event_id)

    filters = [Order.event_id == event_id, Order.status == OrderStatus.completed]
    if status == GuestFilter.checked_in:
        filters.append(Order.checked_in.is_(True))
    elif status == GuestFilter.not_checked_in:
        filters.append(Order.checked_in.is_(False))

    query = select(Order).join(User, User.uuid == Order.user_id)
    if q and q.strip():
        term = q.strip()
        like = f"%{term}%"
        attendee_match = exists().where(
            AttendeeDetail.order_id == Order.uuid,
            or_(
                (AttendeeDetail.first_name + " " + AttendeeDetail.last_name).ilike(like),
                AttendeeDetail.email.ilike(like),
            ),
        )
        conditions = [
            (User.first_name + " " + User.last_name).ilike(like),
            User.email.ilike(like),
            attendee_match,
        ]
        compact = term.replace("-", "")
        if re.fullmatch(r"[0-9a-fA-F]{4,32}", compact):
            conditions.append(cast(Order.uuid, String).ilike(f"{compact.lower()}%"))
        filters.append(or_(*conditions))

    total = session.exec(
        select(func.count()).select_from(Order).join(User, User.uuid == Order.user_id).where(*filters)
    ).one()
    orders = session.exec(
        query.where(*filters)
        .options(selectinload(Order.user), selectinload(Order.ticket_type), selectinload(Order.attendees))
        .order_by(User.first_name, User.last_name)
        .limit(limit)
        .offset(offset)
    ).all()
    return [_guest(session, o) for o in orders], int(total)


def checkin_stats(session: Session, actor: User, event_id: UUID) -> CheckinStats:
    _event_for_checkin(session, actor, event_id)
    row = session.exec(
        select(
            func.count(Order.uuid),
            func.coalesce(func.sum(Order.quantity), 0),
            func.count(Order.uuid).filter(Order.checked_in.is_(True)),
            func.coalesce(func.sum(Order.quantity).filter(Order.checked_in.is_(True)), 0),
        ).where(Order.event_id == event_id, Order.status == OrderStatus.completed)
    ).one()
    orders_total, tickets_total, orders_in, tickets_in = (int(v or 0) for v in row)
    return CheckinStats(
        tickets_checked_in=tickets_in,
        tickets_total=tickets_total,
        orders_checked_in=orders_in,
        orders_total=orders_total,
        percent=round(tickets_in * 100 / tickets_total, 1) if tickets_total else 0.0,
    )


# ---------------------------------------------------------------------------
# Ticket QR (for the attendee)
# ---------------------------------------------------------------------------

def get_ticket_for_viewer(session: Session, viewer: User, order_id: UUID) -> Order:
    """The buyer, an attendee on the booking (by email), or someone running the event."""
    order = session.get(Order, order_id)
    if not order:
        raise AppError("Ticket not found", status_code=404)

    if order.user_id == viewer.uuid or viewer.account_type == AccountType.admin:
        return order
    if any(a.email.lower() == viewer.email.lower() for a in order.attendees):
        return order
    event = session.get(Event, order.event_id)
    if event and (event.organizer_id == viewer.uuid or is_event_staff(session, event.uuid, viewer.uuid)):
        return order
    raise AppError("Ticket not found", status_code=404)


# ---------------------------------------------------------------------------
# Check-in staff
# ---------------------------------------------------------------------------

def _staff_member(row: EventStaff) -> StaffMember:
    return StaffMember(
        user_id=row.user_id,
        full_name=f"{row.user.first_name} {row.user.last_name}".strip(),
        email=row.user.email,
        added_at=row.created_at,
    )


def add_staff(session: Session, actor: User, event_id: UUID, user_id: UUID) -> StaffMember:
    event = get_event(session, event_id)
    ensure_event_access(event, actor)  # only the host / admin, not other staff

    user = session.get(User, user_id)
    if not user:
        raise AppError("User not found", status_code=404)
    if user.uuid == event.organizer_id:
        raise AppError("The host can already check guests in", status_code=400)

    row = session.exec(
        select(EventStaff).where(EventStaff.event_id == event_id, EventStaff.user_id == user_id)
    ).first()
    if not row:
        row = EventStaff(event_id=event_id, user_id=user_id, added_by=actor.uuid)
        session.add(row)
        session.commit()
        session.refresh(row)
    return _staff_member(row)


def list_staff(session: Session, actor: User, event_id: UUID) -> list[StaffMember]:
    event = get_event(session, event_id)
    ensure_event_access(event, actor)
    rows = session.exec(
        select(EventStaff)
        .where(EventStaff.event_id == event_id)
        .options(selectinload(EventStaff.user))
        .order_by(EventStaff.created_at)
    ).all()
    return [_staff_member(r) for r in rows]


def remove_staff(session: Session, actor: User, event_id: UUID, user_id: UUID) -> None:
    event = get_event(session, event_id)
    ensure_event_access(event, actor)
    row = session.exec(
        select(EventStaff).where(EventStaff.event_id == event_id, EventStaff.user_id == user_id)
    ).first()
    if not row:
        raise AppError("This person isn't check-in staff for this event", status_code=404)
    session.delete(row)
    session.commit()


def events_i_staff(session: Session, user: User) -> list[StaffEvent]:
    events = session.exec(
        select(Event)
        .join(EventStaff, EventStaff.event_id == Event.uuid)
        .where(EventStaff.user_id == user.uuid)
        .order_by(Event.event_date.desc())
    ).all()
    return [
        StaffEvent(event_id=e.uuid, title=e.title, event_date=e.event_date, location=e.location)
        for e in events
    ]

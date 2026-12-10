import base64
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlmodel import Session

from auth.dependencies import get_current_user
from checkin.schema import (
    CheckinGuest,
    CheckinStats,
    GuestFilter,
    GuestListPage,
    ManualCheckinRequest,
    ScanRequest,
    ScanResponse,
    StaffEvent,
    StaffInvite,
    StaffInviteCreate,
    StaffInvitePreview,
    StaffMember,
)
from checkin.invites import (
    accept_staff_invite,
    create_staff_invite,
    leave_event,
    list_staff_invites,
    preview_staff_invite,
    resend_staff_invite,
    revoke_staff_invite,
)
from checkin.services import (
    add_staff,
    checkin_stats,
    events_i_staff,
    get_ticket_for_viewer,
    list_guests,
    list_staff,
    manual_checkin,
    remove_staff,
    scan_ticket,
    undo_checkin,
)
from database.session import get_session
from logger import logger
from model.user import User
from utils.qrcode_util import generate_qr_code_base64

router = APIRouter(prefix="/events", tags=["Check-in"])
tickets_router = APIRouter(prefix="/tickets", tags=["Check-in"])
staff_events_router = APIRouter(prefix="/check-in", tags=["Check-in"])
staff_invites_router = APIRouter(prefix="/staff-invites", tags=["Check-in"])


# ---------------------------------------------------------------------------
# Attendee
# ---------------------------------------------------------------------------

@tickets_router.get(
    "/{order_id}/qr",
    responses={200: {"content": {"image/png": {}}}},
    response_class=Response,
)
def ticket_qr(
    order_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> Response:
    """QR code image for a ticket. The buyer, its attendees and the event team can view it."""
    order = get_ticket_for_viewer(session, current_user, order_id)
    return Response(
        content=base64.b64decode(generate_qr_code_base64(str(order.uuid))),
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# ---------------------------------------------------------------------------
# Door (host, admin or check-in staff)
# ---------------------------------------------------------------------------

@router.post("/{event_id}/check-in/scan", response_model=ScanResponse)
def scan_endpoint(
    event_id: UUID,
    data: ScanRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> ScanResponse:
    """
    Check a scanned ticket. ``code`` is what the scanner read (the order ID
    in the QR code) or a typed order ref such as ``C6ED8824``.

    Always returns 200 with a ``result`` for the scanner screen:
    ``checked_in`` (green), ``already_checked_in`` (amber, with the time),
    or ``wrong_event`` / ``cancelled`` / ``not_paid`` / ``invalid`` (red).
    """
    res = scan_ticket(session, current_user, event_id, data.code)
    logger.info("Scan by %s at event %s: %s", current_user.uuid, event_id, res.result.value)
    return res


@router.post("/{event_id}/check-in/manual", response_model=ScanResponse)
def manual_endpoint(
    event_id: UUID,
    data: ManualCheckinRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> ScanResponse:
    """Check someone in by hand (e.g. their phone is dead), by ``order_id`` from the guest list or a typed ``order_ref``."""
    res = manual_checkin(
        session, current_user, event_id, order_id=data.order_id, order_ref_value=data.order_ref
    )
    logger.info("Manual check-in by %s at event %s: %s", current_user.uuid, event_id, res.result.value)
    return res


@router.post("/{event_id}/check-in/{order_id}/undo", response_model=CheckinGuest)
def undo_endpoint(
    event_id: UUID,
    order_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> CheckinGuest:
    """Reverse a check-in made by mistake."""
    guest = undo_checkin(session, current_user, event_id, order_id)
    logger.info("User %s undid check-in of order %s at event %s", current_user.uuid, order_id, event_id)
    return guest


@router.get("/{event_id}/guests", response_model=GuestListPage)
def guests_endpoint(
    event_id: UUID,
    q: str | None = Query(default=None, max_length=200, description="Name, email or order ref"),
    status: GuestFilter | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> GuestListPage:
    """Paid bookings for the event, sorted by buyer name, with search and a checked-in filter."""
    items, total = list_guests(
        session, current_user, event_id, q=q, status=status, limit=limit, offset=offset
    )
    return GuestListPage(items=items, total=total, limit=limit, offset=offset)


@router.get("/{event_id}/check-in/stats", response_model=CheckinStats)
def stats_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> CheckinStats:
    """Live count, e.g. 42 / 120 tickets checked in. Poll every few seconds."""
    return checkin_stats(session, current_user, event_id)


# ---------------------------------------------------------------------------
# Check-in staff (host only)
# ---------------------------------------------------------------------------

@router.get("/{event_id}/staff", response_model=list[StaffMember])
def list_staff_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[StaffMember]:
    return list_staff(session, current_user, event_id)


# Declared before the /staff/{user_id} routes so "invites" and "me" aren't
# read as a user ID.

@router.post("/{event_id}/staff/invites", response_model=StaffInvite, status_code=status.HTTP_201_CREATED)
def invite_staff_endpoint(
    event_id: UUID,
    data: StaffInviteCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> StaffInvite:
    """
    Email someone an invite to be check-in staff for this event (host or admin only).

    They don't need an account yet. Inviting the same email again replaces the
    earlier invite, so only the newest link works.
    """
    invite = create_staff_invite(session, current_user, event_id, data)
    logger.info("User %s invited %s as check-in staff for event %s", current_user.uuid, invite.email, event_id)
    return invite


@router.get("/{event_id}/staff/invites", response_model=list[StaffInvite])
def list_staff_invites_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[StaffInvite]:
    """Invites not yet accepted, including expired ones (compare ``expires_at``) so they can be resent."""
    return list_staff_invites(session, current_user, event_id)


@router.post("/{event_id}/staff/invites/{invite_id}/resend", response_model=StaffInvite)
def resend_staff_invite_endpoint(
    event_id: UUID,
    invite_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> StaffInvite:
    """Send a new link and restart the expiry. The previous link stops working."""
    return resend_staff_invite(session, current_user, event_id, invite_id)


@router.delete("/{event_id}/staff/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_staff_invite_endpoint(
    event_id: UUID,
    invite_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> Response:
    revoke_staff_invite(session, current_user, event_id, invite_id)
    logger.info("User %s revoked staff invite %s for event %s", current_user.uuid, invite_id, event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{event_id}/staff/me", status_code=status.HTTP_204_NO_CONTENT)
def leave_event_endpoint(
    event_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> Response:
    """Check-in staff remove themselves from this event."""
    leave_event(session, current_user, event_id)
    logger.info("User %s left check-in staff for event %s", current_user.uuid, event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{event_id}/staff/{user_id}", response_model=StaffMember, status_code=status.HTTP_201_CREATED)
def add_staff_endpoint(
    event_id: UUID,
    user_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> StaffMember:
    """Add a co-host who can only check guests in at this event."""
    member = add_staff(session, current_user, event_id, user_id)
    logger.info("User %s added %s as check-in staff for event %s", current_user.uuid, user_id, event_id)
    return member


@router.delete("/{event_id}/staff/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_staff_endpoint(
    event_id: UUID,
    user_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> Response:
    remove_staff(session, current_user, event_id, user_id)
    logger.info("User %s removed %s as check-in staff for event %s", current_user.uuid, user_id, event_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@staff_events_router.get("/events", response_model=list[StaffEvent])
def my_staff_events(
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[StaffEvent]:
    """Events the current user was added to as check-in staff (for the staff app's event picker)."""
    return events_i_staff(session, current_user)


# ---------------------------------------------------------------------------
# Accepting a staff invite (the person who got the email)
# ---------------------------------------------------------------------------

@staff_invites_router.get("/{token}", response_model=StaffInvitePreview)
def preview_staff_invite_endpoint(
    token: str,
    session: Session = Depends(get_session),
) -> StaffInvitePreview:
    """
    Details for the invite page. No login needed, so the page can show the
    event and invited email before asking the person to log in or sign up.
    404 if revoked or replaced, 410 if expired or already accepted.
    """
    return preview_staff_invite(session, token)


@staff_invites_router.post("/{token}/accept", response_model=StaffEvent)
def accept_staff_invite_endpoint(
    token: str,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> StaffEvent:
    """
    Become check-in staff for the event. The logged-in account's email must
    match the invited email (403 otherwise). The event then appears in
    ``GET /check-in/events``.
    """
    event = accept_staff_invite(session, current_user, token)
    logger.info("User %s accepted a staff invite for event %s", current_user.uuid, event.event_id)
    return event

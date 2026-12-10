"""
Inviting check-in staff by email.

1. The host invites someone by name and email. We store the invite with a
   SHA-256 hash of a random token and email the person a link holding the
   token itself (like a password reset link).
2. The link opens the frontend invite page, which shows the invite
   (GET /staff-invites/{token}) and asks the person to log in or sign up.
3. Once logged in with the invited email, they accept
   (POST /staff-invites/{token}/accept), which adds them as EventStaff.
   They then see the event in GET /check-in/events and can use the door
   endpoints for it.
"""
import hashlib
import secrets
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from checkin.schema import (
    StaffEvent,
    StaffInvite,
    StaffInviteCreate,
    StaffInvitePreview,
)
from checkin.services import is_event_staff
from core.config import settings
from core.exceptions import AppError
from event.services import ensure_event_access, get_event
from model.event import Event
from model.staff import EventStaff, EventStaffInvite, StaffInviteStatus
from model.user import User
from worker.dispatch import dispatch_email
from worker.tasks import task_send_staff_invite


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _issue_token(invite: EventStaffInvite) -> str:
    """Give the invite a fresh token and expiry; returns the raw token for the email."""
    token = secrets.token_urlsafe(32)
    invite.token_hash = _hash_token(token)
    invite.expires_at = datetime.utcnow() + timedelta(days=settings.STAFF_INVITE_EXPIRES_DAYS)
    return token


def _to_schema(invite: EventStaffInvite) -> StaffInvite:
    return StaffInvite(
        uuid=invite.uuid,
        full_name=invite.full_name,
        email=invite.email,
        status=invite.status,
        expires_at=invite.expires_at,
        created_at=invite.created_at,
    )


def _host_event(session: Session, actor: User, event_id: UUID) -> Event:
    """The event, if ``actor`` is its host or an admin (staff can't invite staff)."""
    event = get_event(session, event_id)
    ensure_event_access(event, actor)
    return event


def _event_invite(session: Session, event_id: UUID, invite_id: UUID) -> EventStaffInvite:
    invite = session.get(EventStaffInvite, invite_id)
    if not invite or invite.event_id != event_id or invite.status != StaffInviteStatus.pending:
        raise AppError("Invite not found", status_code=404)
    return invite


# ---------------------------------------------------------------------------
# Host side
# ---------------------------------------------------------------------------

def create_staff_invite(
    session: Session, actor: User, event_id: UUID, data: StaffInviteCreate
) -> StaffInvite:
    event = _host_event(session, actor, event_id)
    email = str(data.email).strip().lower()

    if event.organizer and event.organizer.email.lower() == email:
        raise AppError("The host can already check guests in", status_code=400)

    existing_user = session.exec(select(User).where(User.email == email)).first()
    if existing_user and is_event_staff(session, event.uuid, existing_user.uuid):
        raise AppError("This person is already check-in staff for this event", status_code=409)

    # Inviting the same email again replaces the earlier invite and its link
    for old in session.exec(
        select(EventStaffInvite).where(
            EventStaffInvite.event_id == event.uuid,
            EventStaffInvite.email == email,
            EventStaffInvite.status == StaffInviteStatus.pending,
        )
    ).all():
        old.status = StaffInviteStatus.revoked
        session.add(old)

    invite = EventStaffInvite(
        event_id=event.uuid,
        email=email,
        full_name=data.full_name.strip(),
        invited_by=actor.uuid,
        token_hash="",
        expires_at=datetime.utcnow(),
    )
    token = _issue_token(invite)
    session.add(invite)
    session.commit()
    session.refresh(invite)

    dispatch_email(task_send_staff_invite, str(invite.uuid), token)
    return _to_schema(invite)


def list_staff_invites(session: Session, actor: User, event_id: UUID) -> list[StaffInvite]:
    """Pending invites, including expired ones so the host can resend them."""
    event = _host_event(session, actor, event_id)
    rows = session.exec(
        select(EventStaffInvite)
        .where(
            EventStaffInvite.event_id == event.uuid,
            EventStaffInvite.status == StaffInviteStatus.pending,
        )
        .order_by(EventStaffInvite.created_at)
    ).all()
    return [_to_schema(r) for r in rows]


def resend_staff_invite(session: Session, actor: User, event_id: UUID, invite_id: UUID) -> StaffInvite:
    """Email a new link (the old one stops working) and restart the expiry."""
    event = _host_event(session, actor, event_id)
    invite = _event_invite(session, event.uuid, invite_id)
    token = _issue_token(invite)
    session.add(invite)
    session.commit()
    session.refresh(invite)

    dispatch_email(task_send_staff_invite, str(invite.uuid), token)
    return _to_schema(invite)


def revoke_staff_invite(session: Session, actor: User, event_id: UUID, invite_id: UUID) -> None:
    event = _host_event(session, actor, event_id)
    invite = _event_invite(session, event.uuid, invite_id)
    invite.status = StaffInviteStatus.revoked
    session.add(invite)
    session.commit()


# ---------------------------------------------------------------------------
# Invitee side
# ---------------------------------------------------------------------------

def _invite_for_token(session: Session, token: str) -> EventStaffInvite:
    invite = session.exec(
        select(EventStaffInvite).where(EventStaffInvite.token_hash == _hash_token(token))
    ).first()
    if invite and invite.status == StaffInviteStatus.accepted:
        raise AppError("This invite has already been accepted", status_code=410)
    if not invite or invite.status != StaffInviteStatus.pending:
        raise AppError("This invite link is no longer valid. Ask the host to send a new one.", status_code=404)
    if invite.expires_at < datetime.utcnow():
        raise AppError("This invite has expired. Ask the host to send a new one.", status_code=410)
    return invite


def preview_staff_invite(session: Session, token: str) -> StaffInvitePreview:
    invite = _invite_for_token(session, token)
    event = session.get(Event, invite.event_id)
    inviter = session.get(User, invite.invited_by)
    return StaffInvitePreview(
        event_id=event.uuid,
        event_title=event.title,
        event_date=event.event_date,
        location=event.location,
        image_url=event.image_url,
        invited_by=event.host_name or (f"{inviter.first_name} {inviter.last_name}".strip() if inviter else ""),
        full_name=invite.full_name,
        email=invite.email,
        expires_at=invite.expires_at,
    )


def accept_staff_invite(session: Session, user: User, token: str) -> StaffEvent:
    invite = _invite_for_token(session, token)

    # The link alone isn't enough: whoever accepts must own the invited email
    if user.email.lower() != invite.email:
        raise AppError(
            f"This invite was sent to {invite.email}. Log in with that email to accept it.",
            status_code=403,
        )

    event = session.get(Event, invite.event_id)
    if event.organizer_id != user.uuid and not is_event_staff(session, event.uuid, user.uuid):
        session.add(EventStaff(event_id=event.uuid, user_id=user.uuid, added_by=invite.invited_by))

    invite.status = StaffInviteStatus.accepted
    invite.accepted_by = user.uuid
    invite.accepted_at = datetime.utcnow()
    session.add(invite)
    try:
        session.commit()
    except IntegrityError:
        # Accepted twice at the same moment: the other request already added them
        session.rollback()

    return StaffEvent(event_id=event.uuid, title=event.title, event_date=event.event_date, location=event.location)


def leave_event(session: Session, user: User, event_id: UUID) -> None:
    """Staff remove themselves from an event."""
    row = session.exec(
        select(EventStaff).where(EventStaff.event_id == event_id, EventStaff.user_id == user.uuid)
    ).first()
    if not row:
        raise AppError("You aren't check-in staff for this event", status_code=404)
    session.delete(row)
    session.commit()

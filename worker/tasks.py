"""
Background email tasks, plus the Celery job that completes past events.

The email tasks are plain functions run by worker.dispatch; they don't use
Celery. Only the past-events job needs the worker and its beat scheduler:
    celery -A worker.celery_app worker --beat --loglevel=info
"""
from __future__ import annotations

import uuid

from sqlmodel import Session, select

from core.config import settings
from database.session import engine
from logger import logger
from utils.email import (
    send_booking_confirmation_email,
    send_contact_message_email,
    send_booking_received_email,
    send_organizer_booking_notification_email,
    send_staff_invite_email,
    send_welcome_email,
)
from utils.qrcode_util import generate_qr_code_base64
from worker.celery_app import celery_app
from event.services import complete_past_events


# ---------------------------------------------------------------------------
# Welcome / invite email
# ---------------------------------------------------------------------------

def task_send_welcome_email(to_email: str, first_name: str) -> None:
    """Send a welcome/invite email to a newly registered user."""
    try:
        send_welcome_email(to_email=to_email, first_name=first_name)
        logger.info("Welcome email dispatched to %s", to_email)
    except Exception:
        logger.exception("Welcome email failed for %s", to_email)
        raise  # dispatch_email retries


# ---------------------------------------------------------------------------
# Booking received email (paid bookings, before payment)
# ---------------------------------------------------------------------------

def task_send_booking_received(order_id: str) -> None:
    """Tell the buyer their paid booking was received and is awaiting payment."""
    from model.booking import Order, OrderStatus

    try:
        with Session(engine) as session:
            order = session.get(Order, uuid.UUID(order_id))
            if not order:
                logger.warning("task_send_booking_received: order %s not found", order_id)
                return
            if order.status != OrderStatus.pending:
                # Already paid or cancelled, so asking for payment would be wrong
                return

            send_booking_received_email(
                to_email=order.user.email,
                buyer_name=f"{order.user.first_name} {order.user.last_name}".strip(),
                event_title=order.event.title,
                event_date=order.event.event_date.strftime("%A, %B %-d %Y · %I:%M %p"),
                event_location=order.event.location,
                ticket_type_name=order.ticket_type.name,
                quantity=order.quantity,
                total_amount=order.total_amount,
                order_ref=str(order.uuid).upper()[:8],
            )
    except Exception:
        logger.exception("Booking received email failed for order %s", order_id)
        raise  # dispatch_email retries


# ---------------------------------------------------------------------------
# Booking confirmation email (attendees + organizer)
# ---------------------------------------------------------------------------

def task_send_booking_confirmation(order_id: str) -> None:
    """
    Fetch order details from the database and:
    1. Send a personalised confirmation email (with QR code) to every attendee.
    2. Notify the event organizer of the new booking.

    Called after a booking is completed (free booking, Paystack webhook, or
    manual payment confirmation).
    """
    from model.booking import AttendeeDetail, Order

    try:
        with Session(engine) as session:
            order = session.get(Order, uuid.UUID(order_id))
            if not order:
                logger.warning("task_send_booking_confirmation: order %s not found", order_id)
                return

            event = order.event
            ticket_type = order.ticket_type
            user = order.user
            organizer = event.organizer

            attendees = list(
                session.exec(
                    select(AttendeeDetail)
                    .where(AttendeeDetail.order_id == order.uuid)
                    .order_by(AttendeeDetail.ticket_index)
                ).all()
            )

        # Build the shared attendee list shown inside every email
        all_attendees = [
            {"name": f"{a.first_name} {a.last_name}".strip(), "email": a.email}
            for a in attendees
        ]

        # Format event date for display
        event_date_str = event.event_date.strftime("%A, %B %-d %Y · %I:%M %p")
        order_ref = str(order.uuid).upper()[:8]

        # Generate a single QR code for this order (encodes the full order UUID)
        try:
            qr_code_b64 = generate_qr_code_base64(str(order.uuid))
        except Exception:
            logger.exception("QR code generation failed for order %s — skipping", order_id)
            qr_code_b64 = None

        # Brevo can't embed images, so its emails load the QR code from this API
        qr_code_url = (
            f"{settings.API_PUBLIC_URL.rstrip('/')}/bookings/{order.uuid}/qr.png"
            if settings.API_PUBLIC_URL
            else None
        )

        # ── 1. Send one confirmation email per attendee ──────────────────
        recipients = attendees if attendees else None
        if recipients:
            for ticket_number, attendee in enumerate(recipients, start=1):
                send_booking_confirmation_email(
                    ticket_number=ticket_number,
                    to_email=attendee.email,
                    attendee_name=f"{attendee.first_name} {attendee.last_name}".strip(),
                    event_title=event.title,
                    event_date=event_date_str,
                    event_location=event.location,
                    event_duration=event.duration,
                    ticket_type_name=ticket_type.name,
                    quantity=order.quantity,
                    total_amount=order.total_amount,
                    order_ref=order_ref,
                    all_attendees=all_attendees,
                    qr_code_base64=qr_code_b64,
                    qr_code_url=qr_code_url,
                    host_name=event.host_name,
                    host_phone=event.host_phone,
                )
        else:
            # Fallback: send to the account owner if no attendee records exist
            send_booking_confirmation_email(
                to_email=user.email,
                attendee_name=f"{user.first_name} {user.last_name}".strip(),
                event_title=event.title,
                event_date=event_date_str,
                event_location=event.location,
                event_duration=event.duration,
                ticket_type_name=ticket_type.name,
                quantity=order.quantity,
                total_amount=order.total_amount,
                order_ref=order_ref,
                all_attendees=all_attendees,
                qr_code_base64=qr_code_b64,
                qr_code_url=qr_code_url,
                host_name=event.host_name,
                host_phone=event.host_phone,
            )

        # ── 2. Notify the organizer ──────────────────────────────────────
        buyer_name = f"{user.first_name} {user.last_name}".strip()
        try:
            send_organizer_booking_notification_email(
                to_email=organizer.email,
                organizer_name=f"{organizer.first_name} {organizer.last_name}".strip(),
                event_title=event.title,
                event_date=event_date_str,
                buyer_name=buyer_name,
                buyer_email=user.email,
                ticket_type_name=ticket_type.name,
                quantity=order.quantity,
                total_amount=order.total_amount,
                order_ref=order_ref,
            )
        except Exception:
            # Don't fail the whole task if organizer notification fails
            logger.exception("Organizer notification failed for order %s", order_id)

        logger.info(
            "Booking confirmation emails sent for order %s (%d recipient(s))",
            order_id,
            len(all_attendees) or 1,
        )

    except Exception:
        logger.exception("Booking confirmation email failed for order %s", order_id)
        raise  # dispatch_email retries


# ---------------------------------------------------------------------------
# Contact form message (to the support inbox)
# ---------------------------------------------------------------------------

def task_send_contact_message(
    inbox_email: str,
    sender_name: str,
    sender_email: str,
    topic: str | None,
    message: str,
) -> None:
    """Forward a contact form submission to the support inbox."""
    try:
        send_contact_message_email(
            inbox_email=inbox_email,
            sender_name=sender_name,
            sender_email=sender_email,
            topic=topic,
            message=message,
        )
    except Exception:
        logger.exception("Contact message from %s failed", sender_email)
        raise  # dispatch_email retries


# ---------------------------------------------------------------------------
# Check-in staff invite
# ---------------------------------------------------------------------------

def task_send_staff_invite(invite_id: str, token: str) -> None:
    """Email an invite link. ``token`` is the raw token; only its hash is stored."""
    import hashlib

    from model.event import Event
    from model.staff import EventStaffInvite, StaffInviteStatus
    from model.user import User

    try:
        with Session(engine) as session:
            invite = session.get(EventStaffInvite, uuid.UUID(invite_id))
            if (
                not invite
                or invite.status != StaffInviteStatus.pending
                or invite.token_hash != hashlib.sha256(token.encode()).hexdigest()
            ):
                # Revoked, accepted or resent since: this link no longer works
                return
            event = session.get(Event, invite.event_id)
            inviter = session.get(User, invite.invited_by)
            invited_by = event.host_name or (
                f"{inviter.first_name} {inviter.last_name}".strip() if inviter else "The host"
            )
            details = dict(
                to_email=invite.email,
                full_name=invite.full_name,
                token=token,
                invited_by=invited_by,
                event_title=event.title,
                event_date=event.event_date.strftime("%A, %B %-d %Y · %I:%M %p") if event.event_date else "To be announced",
                event_location=event.location,
            )

        send_staff_invite_email(**details)
        logger.info("Staff invite email dispatched for invite %s", invite_id)
    except Exception:
        logger.exception("Staff invite email failed for invite %s", invite_id)
        raise  # dispatch_email retries


# ---------------------------------------------------------------------------
# Periodic: auto-complete past events (scheduled by Celery beat)
# ---------------------------------------------------------------------------

@celery_app.task(name="tasks.complete_past_events")
def task_complete_past_events() -> int:
    """Mark published events whose end time has passed as completed."""
    from event.services import complete_past_events

    with Session(engine) as session:
        updated = complete_past_events(session)

    if updated:
        logger.info("Auto-completed %d past event(s)", updated)
    return updated

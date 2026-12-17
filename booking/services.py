
import hashlib
import hmac
import json
import uuid as _uuid
from datetime import datetime, timedelta

import httpx
from pydantic import ValidationError
from sqlmodel import Session, select

from booking.schema import AttendeeDetailCreate
from core.config import settings
from core.exceptions import AppError
from database.session import engine
from logger import logger
from model.booking import (
    AttendeeDetail,
    Cart,
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Payout,
    PayoutStatus,
)
from model.event import Event, EventStatus, TicketType
from model.user import AccountType, User
from utils.paystack import fetch_transaction
from worker.dispatch import dispatch_email
from worker.tasks import (
    task_send_booking_confirmation,
    task_send_booking_received,
)


def _calc_admin_commission(amount: int) -> int:
    """Return the admin's share in kobo."""
    return int(amount * settings.ADMIN_COMMISSION_RATE)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _get_event_and_ticket_type(
    session: Session,
    event_id: _uuid.UUID,
    ticket_type_id: _uuid.UUID,
) -> tuple[Event, TicketType]:
    event = session.get(Event, event_id)

    if not event or event.status != EventStatus.published:
        raise AppError(
            "Event not found or not available",
            status_code=404,
        )

    ticket_type = session.get(TicketType, ticket_type_id)

    if not ticket_type or ticket_type.event_id != event.uuid:
        raise AppError(
            "Ticket type not found for this event",
            status_code=404,
        )

    return event, ticket_type


def _split_full_name(full_name: str) -> tuple[str, str]:
    parts = full_name.strip().split(maxsplit=1)

    if not parts:
        raise ValueError("Attendee full name cannot be empty")

    first_name = parts[0]
    last_name = parts[1] if len(parts) > 1 else ""

    return first_name, last_name


def _save_attendees(
    session: Session,
    order: Order,
    attendees: list[AttendeeDetailCreate],
) -> None:
    for index, attendee in enumerate(attendees, start=1):
        first_name, last_name = _split_full_name(attendee.full_name)

        session.add(
            AttendeeDetail(
                order_id=order.uuid,
                ticket_index=index,
                first_name=first_name,
                last_name=last_name,
                email=str(attendee.email),
                phone=attendee.phone,
            )
        )


# ---------------------------------------------------------------------------
# Booking CRUD
# ---------------------------------------------------------------------------

def create_booking(
    session: Session,
    user: User,
    *,
    event_id: _uuid.UUID,
    ticket_type_id: _uuid.UUID,
    quantity: int,
    attendees: list[AttendeeDetailCreate],
) -> Order:
    event, ticket_type = _get_event_and_ticket_type(
        session,
        event_id,
        ticket_type_id,
    )

    available = ticket_type.total_quantity - ticket_type.sold_quantity

    if quantity > available:
        raise AppError(
            f"Only {available} ticket(s) available for '{ticket_type.name}'",
            status_code=400,
        )

    is_free = event.event_type.value == "free"

    order = Order(
        user_id=user.uuid,
        event_id=event.uuid,
        ticket_type_id=ticket_type.uuid,
        quantity=quantity,
        total_amount=0 if is_free else ticket_type.price * quantity,
        is_free=is_free,
        status=(
            OrderStatus.completed
            if is_free
            else OrderStatus.pending
        ),
    )

    session.add(order)
    session.flush()

    _save_attendees(session, order, attendees)

    if is_free:
        ticket_type.sold_quantity += quantity
        session.add(ticket_type)

    session.commit()
    session.refresh(order)

    if is_free:
        session.add(
            Payment(
                order_id=order.uuid,
                amount=0,
                admin_commission=0,
                status=PaymentStatus.completed,
                provider="free",
            )
        )
        session.commit()
        session.refresh(order)

        dispatch_email(
            task_send_booking_confirmation,
            str(order.uuid),
        )
    else:
        dispatch_email(
            task_send_booking_received,
            str(order.uuid),
        )

    return order


def list_user_bookings(
    session: Session,
    user: User,
) -> list[Order]:
    return list(
        session.exec(
            select(Order)
            .where(Order.user_id == user.uuid)
            .order_by(Order.created_at.desc())
        ).all()
    )


def get_booking(
    session: Session,
    user: User,
    order_id: _uuid.UUID,
) -> Order:
    order = session.get(Order, order_id)

    if not order:
        raise AppError(
            "Booking not found",
            status_code=404,
        )

    if user.account_type == AccountType.admin:
        return order

    if (
        order.user_id != user.uuid
        and order.event.organizer_id != user.uuid
    ):
        raise AppError(
            "You do not have permission to view this booking",
            status_code=403,
        )

    return order


def get_booking_attendees(
    session: Session,
    user: User,
    order_id: _uuid.UUID,
) -> list[AttendeeDetail]:
    order = get_booking(
        session,
        user,
        order_id,
    )

    return list(
        session.exec(
            select(AttendeeDetail)
            .where(AttendeeDetail.order_id == order.uuid)
            .order_by(AttendeeDetail.ticket_index)
        ).all()
    )


def cancel_booking(
    session: Session,
    user: User,
    order_id: _uuid.UUID,
) -> Order:
    """
    Cancel an eligible booking belonging to the authenticated buyer.

    Paid bookings require a separate refund workflow.
    """

    try:
        order = session.exec(
            select(Order)
            .where(Order.uuid == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()

        if not order:
            raise AppError(
                "Booking not found",
                status_code=404,
            )

        if order.user_id != user.uuid:
            raise AppError(
                "You can only cancel your own bookings",
                status_code=403,
            )

        if order.status in (
            OrderStatus.cancelled,
            OrderStatus.refunded,
        ):
            raise AppError(
                f"Booking is already {order.status.value}",
                status_code=400,
            )

        if order.checked_in:
            raise AppError(
                "A checked-in booking cannot be cancelled",
                status_code=400,
            )

        if order.status == OrderStatus.pending:
            if order.paystack_reference:
                raise AppError(
                    "This booking has a payment attempt awaiting resolution. "
                    "Please check your payment status before cancelling.",
                    status_code=409,
                )

            order.status = OrderStatus.cancelled

        elif order.status == OrderStatus.completed:
            if not order.is_free or order.total_amount != 0:
                raise AppError(
                    "Paid bookings require a refund request. "
                    "Cancellation is not available through this endpoint.",
                    status_code=400,
                )

            payment = order.payment

            if payment and payment.amount != 0:
                raise AppError(
                    "This booking has a payment record that requires review.",
                    status_code=409,
                )

            ticket_type = session.exec(
                select(TicketType)
                .where(TicketType.uuid == order.ticket_type_id)
                .with_for_update()
                .execution_options(populate_existing=True)
            ).first()

            if not ticket_type:
                raise AppError(
                    "Ticket type not found",
                    status_code=404,
                )

            if ticket_type.sold_quantity < order.quantity:
                raise AppError(
                    "Ticket inventory is inconsistent. Please contact support.",
                    status_code=409,
                )

            ticket_type.sold_quantity -= order.quantity
            session.add(ticket_type)

            order.status = OrderStatus.cancelled

        else:
            raise AppError(
                "This booking cannot be cancelled",
                status_code=400,
            )

        order.updated_at = datetime.utcnow()
        session.add(order)

        session.commit()
        session.refresh(order)

        return order

    except Exception:
        session.rollback()
        raise


# ---------------------------------------------------------------------------
# Manual payment (the endpoint is admin only)
# ---------------------------------------------------------------------------

def pay_booking(
    session: Session,
    user: User,
    order_id: _uuid.UUID,
    *,
    provider: str,
    reference: str | None,
) -> Order:
    order = get_booking(
        session,
        user,
        order_id,
    )

    if order.is_free:
        raise AppError(
            "Free bookings do not require payment",
            status_code=400,
        )

    if order.status != OrderStatus.pending:
        raise AppError(
            f"Booking is already {order.status.value}",
            status_code=400,
        )

    ticket_type = order.ticket_type
    available = ticket_type.total_quantity - ticket_type.sold_quantity

    if order.quantity > available:
        raise AppError(
            f"Only {available} ticket(s) remain for '{ticket_type.name}'",
            status_code=400,
        )

    ticket_type.sold_quantity += order.quantity
    order.status = OrderStatus.completed
    order.updated_at = datetime.utcnow()

    session.add(ticket_type)
    session.add(order)

    session.add(
        Payment(
            order_id=order.uuid,
            amount=order.total_amount,
            admin_commission=_calc_admin_commission(order.total_amount),
            status=PaymentStatus.completed,
            provider=provider,
            reference=reference,
        )
    )

    session.commit()
    session.refresh(order)

    dispatch_email(
        task_send_booking_confirmation,
        str(order.uuid),
    )

    return order


# ---------------------------------------------------------------------------
# Paystack payment initialization
# ---------------------------------------------------------------------------

def _paystack_headers() -> dict:
    if not settings.PAYSTACK_SECRET_KEY:
        raise AppError(
            "Payment service is not configured. Please contact support.",
            status_code=503,
        )

    return {
        "Authorization": f"Bearer {settings.PAYSTACK_SECRET_KEY}",
        "Content-Type": "application/json",
    }


def initialize_paystack_payment(
    session: Session,
    user: User,
    order_id: _uuid.UUID,
) -> dict:
    """
    Initialize a Paystack transaction for an order.

    Returns authorization_url, access_code and reference.
    """

    order = get_booking(
        session,
        user,
        order_id,
    )

    if order.is_free:
        raise AppError(
            "Free bookings do not require payment",
            status_code=400,
        )

    if order.status != OrderStatus.pending:
        raise AppError(
            f"Cannot pay for a booking that is already '{order.status.value}'",
            status_code=400,
        )

    # Resolve an earlier payment attempt before initializing another one.
    if order.paystack_reference:
        reconcile_reference(
            session,
            order.paystack_reference,
        )

        session.refresh(order)

        if order.status != OrderStatus.pending:
            raise AppError(
                f"This booking is already '{order.status.value}'",
                status_code=409,
            )

    attendees = session.exec(
        select(AttendeeDetail)
        .where(AttendeeDetail.order_id == order.uuid)
        .order_by(AttendeeDetail.ticket_index)
    ).all()

    primary_attendee = attendees[0] if attendees else None

    email = (
        primary_attendee.email
        if primary_attendee
        else user.email
    )

    customer_name = (
        primary_attendee.full_name
        if primary_attendee
        else f"{user.first_name} {user.last_name}"
    )

    payload = {
        "email": email,
        "amount": order.total_amount,
        "currency": "NGN",
        "reference": (
            f"EVVENT-{order.uuid}-{_uuid.uuid4().hex[:8]}"
        ),
        "metadata": {
            "order_id": str(order.uuid),
            "customer_name": customer_name,
            "event_id": str(order.event_id),
        },
        "callback_url": (
            f"{settings.PAYSTACK_BASE_URL}/payment-callback"
        ),
    }

    try:
        with httpx.Client(timeout=15) as client:
            response = client.post(
                "https://api.paystack.co/transaction/initialize",
                json=payload,
                headers=_paystack_headers(),
            )

            response.raise_for_status()
            response_data = response.json()

    except httpx.HTTPStatusError as exc:
        logger.error(
            "Paystack payment initialization failed: HTTP %s",
            exc.response.status_code,
        )
        raise AppError(
            "Payment initialization failed. Please try again.",
            status_code=502,
        ) from exc

    except httpx.RequestError as exc:
        raise AppError(
            "Could not reach payment provider. Please try again.",
            status_code=503,
        ) from exc

    if not response_data.get("status"):
        raise AppError(
            response_data.get(
                "message",
                "Payment initialization failed",
            ),
            status_code=502,
        )

    response_payload = response_data.get("data") or {}

    reference = response_payload.get("reference")
    authorization_url = response_payload.get("authorization_url")
    access_code = response_payload.get("access_code")

    if not reference or not authorization_url or not access_code:
        raise AppError(
            "Paystack returned an incomplete payment initialization response.",
            status_code=502,
        )

    # Persist the reference so the webhook can identify the order.
    order.paystack_reference = reference
    order.updated_at = datetime.utcnow()

    session.add(order)
    session.commit()

    return {
        "order_id": order.uuid,
        "authorization_url": authorization_url,
        "access_code": access_code,
        "reference": reference,
        "amount": order.total_amount,
    }


# ---------------------------------------------------------------------------
# Event feature payment
# ---------------------------------------------------------------------------

def _handle_feature_payment(
    session: Session,
    reference: str,
) -> bool:
    """
    Handle an event feature-fee payment.

    Returns True when the reference belongs to a feature payment.
    """

    if not isinstance(reference, str) or not reference:
        return False

    event = session.exec(
        select(Event)
        .where(Event.feature_paystack_reference == reference)
    ).first()

    if not event:
        return False

    if event.featured and event.status == EventStatus.published:
        return True

    event.featured = True
    event.status = EventStatus.published

    session.add(event)
    session.commit()

    return True


# ---------------------------------------------------------------------------
# Paystack payout transfer webhook handling
# ---------------------------------------------------------------------------

def _handle_paystack_transfer_event(
    session: Session,
    event_type: str,
    transfer_data: dict,
) -> None:
    """
    Process a signed Paystack transfer webhook.

    Validates the transfer reference, amount, currency, provider status
    and transfer code before updating a payout.
    """

    expected_statuses = {
        "transfer.success": "success",
        "transfer.failed": "failed",
        "transfer.reversed": "reversed",
    }

    expected_status = expected_statuses.get(event_type)

    if not expected_status:
        return

    reference = transfer_data.get("reference")
    amount = transfer_data.get("amount")
    currency = transfer_data.get("currency")
    provider_status = transfer_data.get("status")
    transfer_code = transfer_data.get("transfer_code")

    if not isinstance(reference, str) or not reference:
        logger.error(
            "Paystack transfer event has no valid reference"
        )
        return

    if type(amount) is not int:
        logger.error(
            "Paystack transfer %s has an invalid amount",
            reference,
        )
        return

    if currency != "NGN":
        logger.error(
            "Paystack transfer %s has unexpected currency %s",
            reference,
            currency,
        )
        return

    if provider_status != expected_status:
        logger.error(
            "Paystack transfer %s event/status mismatch: %s / %s",
            reference,
            event_type,
            provider_status,
        )
        return

    if not isinstance(transfer_code, str) or not transfer_code:
        logger.error(
            "Paystack transfer %s has no valid transfer code",
            reference,
        )
        return

    try:
        payout = session.exec(
            select(Payout)
            .where(Payout.transfer_reference == reference)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()

        if not payout:
            logger.warning(
                "No payout found for Paystack transfer reference %s",
                reference,
            )
            session.rollback()
            return

        if payout.amount != amount:
            logger.error(
                "Paystack transfer amount mismatch for payout %s: "
                "expected %s kobo, received %s kobo",
                payout.uuid,
                payout.amount,
                amount,
            )
            session.rollback()
            return

        if (
            payout.transfer_code
            and payout.transfer_code != transfer_code
        ):
            logger.error(
                "Paystack transfer code mismatch for payout %s",
                payout.uuid,
            )
            session.rollback()
            return

        # Duplicate webhook delivery: do not apply the same transition twice.
        if (
            event_type == "transfer.success"
            and payout.status == PayoutStatus.paid
        ):
            session.commit()
            return

        if (
            event_type == "transfer.failed"
            and payout.status == PayoutStatus.failed
        ):
            session.commit()
            return

        if (
            event_type == "transfer.reversed"
            and payout.status == PayoutStatus.reversed
        ):
            session.commit()
            return

        if event_type in (
            "transfer.success",
            "transfer.failed",
        ):
            if payout.status != PayoutStatus.processing:
                logger.error(
                    "Transfer %s cannot apply event %s to payout status %s",
                    reference,
                    event_type,
                    payout.status.value,
                )
                session.rollback()
                return

        if event_type == "transfer.reversed":
            if payout.status not in (
                PayoutStatus.processing,
                PayoutStatus.paid,
            ):
                logger.error(
                    "Transfer %s cannot reverse payout status %s",
                    reference,
                    payout.status.value,
                )
                session.rollback()
                return

        # The webhook can arrive before the initiation request stores this.
        payout.transfer_code = transfer_code

        now = datetime.utcnow()

        if event_type == "transfer.success":
            payout.status = PayoutStatus.paid
            payout.paid_at = now
            payout.failure_reason = None

        elif event_type == "transfer.failed":
            payout.status = PayoutStatus.failed
            payout.failure_reason = (
                transfer_data.get("reason")
                or "Paystack reported that the transfer failed."
            )[:500]

        elif event_type == "transfer.reversed":
            payout.status = PayoutStatus.reversed
            payout.reversed_at = now
            payout.failure_reason = (
                transfer_data.get("reason")
                or "Paystack reported that the transfer was reversed."
            )[:500]

        payout.updated_at = now

        session.add(payout)
        session.commit()

        logger.info(
            "Payout %s updated to %s from Paystack event %s",
            payout.uuid,
            payout.status.value,
            event_type,
        )

    except Exception:
        session.rollback()
        logger.exception(
            "Could not update payout from Paystack event %s",
            event_type,
        )
        raise


# ---------------------------------------------------------------------------
# Paystack ticket-order webhook fulfilment
# ---------------------------------------------------------------------------

def _find_paystack_order_id(
    session: Session,
    reference: str,
) -> _uuid.UUID | None:
    """
    Find the order associated with a Paystack reference.

    Falls back to the order ID embedded in:
    EVVENT-<order UUID>-<attempt suffix>
    """

    order_id = session.exec(
        select(Order.uuid)
        .where(Order.paystack_reference == reference)
    ).first()

    if order_id:
        return order_id

    if not reference.startswith("EVVENT-"):
        return None

    try:
        return _uuid.UUID(
            reference.removeprefix("EVVENT-")[:36]
        )
    except ValueError:
        return None


def _fulfil_paystack_order(
    session: Session,
    transaction: dict,
) -> Order | None:
    """
    Complete an order paid for by a Paystack transaction.

    The transaction must come from a signed webhook or Paystack's
    transaction verification API.

    The order is locked to prevent simultaneous webhook and
    reconciliation processes from fulfilling it twice.
    """

    if transaction.get("status") != "success":
        return None

    reference = transaction.get("reference")

    if not isinstance(reference, str) or not reference:
        return None

    order_id = _find_paystack_order_id(
        session,
        reference,
    )

    if not order_id:
        return None

    try:
        order = session.exec(
            select(Order)
            .where(Order.uuid == order_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()

        if not order:
            session.rollback()
            return None

        if order.status != OrderStatus.pending:
            if (
                not order.payment
                or order.payment.reference != reference
            ):
                logger.error(
                    "Paystack payment %s succeeded but order %s "
                    "is already %s; a refund may be due",
                    reference,
                    order.uuid,
                    order.status.value,
                )

            session.commit()
            return order

        if (
            transaction.get("amount") != order.total_amount
            or transaction.get("currency") != "NGN"
        ):
            logger.error(
                "Paystack payment %s does not match the amount "
                "or currency of order %s",
                reference,
                order.uuid,
            )
            session.rollback()
            return order

        ticket_type = session.exec(
            select(TicketType)
            .where(TicketType.uuid == order.ticket_type_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()

        if not ticket_type:
            logger.error(
                "Ticket type for paid order %s was not found",
                order.uuid,
            )
            session.rollback()
            return None

        available = (
            ticket_type.total_quantity
            - ticket_type.sold_quantity
        )

        if order.quantity > available:
            logger.error(
                "Order %s was paid (%s) after tickets sold out; "
                "a refund is due",
                order.uuid,
                reference,
            )

            order.status = OrderStatus.cancelled
            order.updated_at = datetime.utcnow()

            session.add(order)
            session.commit()

            return order

        ticket_type.sold_quantity += order.quantity
        order.status = OrderStatus.completed
        order.updated_at = datetime.utcnow()

        session.add(ticket_type)
        session.add(order)

        session.add(
            Payment(
                order_id=order.uuid,
                amount=order.total_amount,
                admin_commission=_calc_admin_commission(
                    order.total_amount
                ),
                status=PaymentStatus.completed,
                provider="paystack",
                reference=reference,
            )
        )

        session.commit()

        dispatch_email(
            task_send_booking_confirmation,
            str(order.uuid),
        )

        return order

    except Exception:
        session.rollback()
        logger.exception(
            "Could not fulfil Paystack order for reference %s",
            reference,
        )
        raise


# ---------------------------------------------------------------------------
# Single Paystack webhook dispatcher
# ---------------------------------------------------------------------------

def verify_paystack_webhook(
    session: Session,
    payload: bytes,
    signature: str,
) -> None:
    """
    Verify Paystack's webhook signature and dispatch supported events.

    Handles:
    - Organizer payout transfer events.
    - Existing ticket payment events.
    - Existing event feature-payment events.

    The original raw request body is used for signature verification.
    """

    if not settings.PAYSTACK_SECRET_KEY:
        raise AppError(
            "Payment service is not configured",
            status_code=503,
        )

    expected = hmac.new(
        settings.PAYSTACK_SECRET_KEY.encode("utf-8"),
        payload,
        hashlib.sha512,
    ).hexdigest()

    if not hmac.compare_digest(expected, signature):
        raise AppError(
            "Invalid webhook signature",
            status_code=400,
        )

    try:
        body = json.loads(payload)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise AppError(
            "Invalid webhook payload",
            status_code=400,
        )

    if not isinstance(body, dict):
        raise AppError(
            "Invalid webhook payload",
            status_code=400,
        )

    event_type = body.get("event")
    data = body.get("data")

    if not isinstance(data, dict):
        raise AppError(
            "Invalid webhook data",
            status_code=400,
        )

    # 1. Organizer payout transfers.
    if event_type in (
        "transfer.success",
        "transfer.failed",
        "transfer.reversed",
    ):
        _handle_paystack_transfer_event(
            session,
            event_type,
            data,
        )
        return

    # 2. Ignore event types that this application does not process.
    if event_type != "charge.success":
        return

    # 3. Event feature payments.
    reference = data.get("reference", "")

    if _handle_feature_payment(session, reference):
        return

    # 4. Ticket-order payments.
    _fulfil_paystack_order(
        session,
        data,
    )


# ---------------------------------------------------------------------------
# Paystack payment reconciliation
# ---------------------------------------------------------------------------

def pending_paystack_references(
    session: Session,
    *,
    since: datetime | None = None,
) -> list[str]:
    """Return references belonging to pending orders."""

    query = select(Order.paystack_reference).where(
        Order.status == OrderStatus.pending,
        Order.paystack_reference.is_not(None),
    )

    if since is not None:
        query = query.where(
            Order.updated_at >= since
        )

    return list(
        session.exec(
            query.order_by(Order.created_at)
        ).all()
    )


def reconcile_reference(
    session: Session,
    reference: str,
) -> str:
    """
    Verify one Paystack transaction and fulfil its order if successful.
    """

    transaction = fetch_transaction(reference)

    if not transaction:
        return "not found on Paystack"

    if transaction.get("status") != "success":
        return f"not paid ({transaction.get('status')})"

    order = _fulfil_paystack_order(
        session,
        transaction,
    )

    return (
        order.status.value
        if order
        else "no matching order"
    )


def reconcile_recent_orders() -> None:
    """
    Check recent pending orders whose payment webhooks may have been missed.
    """

    since = datetime.utcnow() - timedelta(
        hours=settings.PAYSTACK_RECONCILE_LOOKBACK_HOURS
    )

    with Session(engine) as session:
        references = pending_paystack_references(
            session,
            since=since,
        )

    for reference in references:
        try:
            with Session(engine) as session:
                outcome = reconcile_reference(
                    session,
                    reference,
                )

            if outcome == OrderStatus.completed.value:
                logger.info(
                    "Completed paid order for %s without a webhook",
                    reference,
                )

        except Exception:
            logger.exception(
                "Could not check Paystack payment %s",
                reference,
            )


# ---------------------------------------------------------------------------
# Cart (Booking Wishlist)
# ---------------------------------------------------------------------------

def add_to_cart(
    session: Session,
    user: User,
    *,
    event_id: _uuid.UUID,
    ticket_type_id: _uuid.UUID,
    quantity: int,
) -> Cart:
    """
    Add a ticket selection to the user's cart.

    An existing item for the same event and ticket type has its
    quantity updated. Otherwise, a new item is created.
    """

    event, ticket_type = _get_event_and_ticket_type(
        session,
        event_id,
        ticket_type_id,
    )

    available = (
        ticket_type.total_quantity
        - ticket_type.sold_quantity
    )

    if quantity > available:
        raise AppError(
            f"Only {available} ticket(s) available for '{ticket_type.name}'",
            status_code=400,
        )

    existing = session.exec(
        select(Cart).where(
            Cart.user_id == user.uuid,
            Cart.event_id == event.uuid,
            Cart.ticket_type_id == ticket_type.uuid,
        )
    ).first()

    if existing:
        existing.quantity = quantity
        existing.updated_at = datetime.utcnow()

        session.add(existing)
        session.commit()
        session.refresh(existing)

        return existing

    cart_item = Cart(
        user_id=user.uuid,
        event_id=event.uuid,
        ticket_type_id=ticket_type.uuid,
        quantity=quantity,
    )

    session.add(cart_item)
    session.commit()
    session.refresh(cart_item)

    return cart_item


def list_cart(
    session: Session,
    user: User,
) -> list[Cart]:
    return list(
        session.exec(
            select(Cart)
            .where(Cart.user_id == user.uuid)
            .order_by(Cart.created_at.desc())
        ).all()
    )


def get_cart_item(
    session: Session,
    user: User,
    cart_item_id: _uuid.UUID,
) -> Cart:
    item = session.get(Cart, cart_item_id)

    if not item or item.user_id != user.uuid:
        raise AppError(
            "Cart item not found",
            status_code=404,
        )

    return item


def update_cart_item(
    session: Session,
    user: User,
    cart_item_id: _uuid.UUID,
    *,
    quantity: int | None = None,
    attendees: list | None = None,
) -> Cart:
    item = get_cart_item(
        session,
        user,
        cart_item_id,
    )

    if quantity is not None:
        ticket_type = item.ticket_type

        available = (
            ticket_type.total_quantity
            - ticket_type.sold_quantity
        )

        if quantity > available:
            raise AppError(
                f"Only {available} ticket(s) available for '{ticket_type.name}'",
                status_code=400,
            )

        item.quantity = quantity

    if attendees is not None:
        capped_attendees = attendees[:item.quantity]
        item.attendees = [
            attendee.model_dump()
            for attendee in capped_attendees
        ]

    item.updated_at = datetime.utcnow()

    session.add(item)
    session.commit()
    session.refresh(item)

    return item


def remove_from_cart(
    session: Session,
    user: User,
    cart_item_id: _uuid.UUID,
) -> None:
    item = get_cart_item(
        session,
        user,
        cart_item_id,
    )

    session.delete(item)
    session.commit()


def checkout_cart_item(
    session: Session,
    user: User,
    cart_item_id: _uuid.UUID,
) -> Order:
    """
    Convert a cart item into a booking.

    All attendee forms must be complete before checkout.
    The cart item is deleted after the booking is created.
    """

    item = get_cart_item(
        session,
        user,
        cart_item_id,
    )

    saved_attendees = item.attendees or []

    if len(saved_attendees) != item.quantity:
        raise AppError(
            f"All {item.quantity} attendee form(s) must be filled before checkout. "
            f"Currently {len(saved_attendees)} saved.",
            status_code=400,
        )

    attendee_objects: list[AttendeeDetailCreate] = []

    for index, raw in enumerate(saved_attendees, start=1):
        missing = [
            field
            for field in ("full_name", "email", "phone")
            if not raw.get(field)
        ]

        if missing:
            raise AppError(
                f"Attendee #{index} is missing: {', '.join(missing)}",
                status_code=400,
            )

        try:
            attendee = AttendeeDetailCreate(
                full_name=raw["full_name"],
                email=raw["email"],
                confirm_email=raw["email"],
                phone=raw["phone"],
            )

        except ValidationError as exc:
            reason = (
                exc.errors()[0]["msg"]
                .removeprefix("Value error, ")
            )

            raise AppError(
                f"Attendee #{index}: {reason}",
                status_code=400,
            ) from exc

        attendee_objects.append(attendee)

    order = create_booking(
        session,
        user,
        event_id=item.event_id,
        ticket_type_id=item.ticket_type_id,
        quantity=item.quantity,
        attendees=attendee_objects,
    )

    session.delete(item)
    session.commit()

    return order



def verify_paystack_payment(
    session: Session,
    user: User,
    reference: str,
) -> Order:
    """
    Verify a customer's Paystack payment using Paystack's API.

    Only the owner of the booking can verify it.
    The payment is fulfilled only after Paystack confirms success.
    """

    if not isinstance(reference, str) or not reference.strip():
        raise AppError(
            "A valid payment reference is required.",
            status_code=400,
        )

    reference = reference.strip()

    # Find the booking associated with this exact reference.
    order = session.exec(
        select(Order).where(
            Order.paystack_reference == reference
        )
    ).first()

    if not order:
        raise AppError(
            "No booking was found for this payment reference.",
            status_code=404,
        )

    # Do not allow another customer to verify or access this booking.
    if order.user_id != user.uuid:
        raise AppError(
            "You do not have permission to verify this payment.",
            status_code=403,
        )

    # If already completed, return the existing booking.
    # Do not create another payment or issue tickets again.
    if order.status == OrderStatus.completed:
        return order

    if order.status != OrderStatus.pending:
        raise AppError(
            f"This booking cannot be verified because its status is "
            f"'{order.status.value}'.",
            status_code=409,
        )

    try:
        # Ask Paystack directly. Never trust the callback URL alone.
        transaction = fetch_transaction(reference)

    except Exception as exc:
        logger.exception(
            "Could not verify Paystack payment %s",
            reference,
        )
        raise AppError(
            "Could not verify your payment right now. Please try again.",
            status_code=503,
        ) from exc

    if not transaction:
        raise AppError(
            "Payment reference was not found on Paystack.",
            status_code=404,
        )

    # Confirm the provider returned the exact reference requested.
    if transaction.get("reference") != reference:
        raise AppError(
            "Paystack returned a mismatched payment reference.",
            status_code=400,
        )

    # Do not fulfil unsuccessful or pending transactions.
    if transaction.get("status") != "success":
        raise AppError(
            "Paystack has not confirmed this payment as successful.",
            status_code=409,
        )

    # Validate the amount and currency before fulfilling the booking.
    if (
        transaction.get("amount") != order.total_amount
        or transaction.get("currency") != "NGN"
    ):
        logger.error(
            "Payment verification mismatch for order %s, reference %s",
            order.uuid,
            reference,
        )
        raise AppError(
            "The payment amount or currency does not match this booking. "
            "Please contact support.",
            status_code=409,
        )

    # Reuse the same locked, idempotent fulfilment path as the webhook.
    fulfilled_order = _fulfil_paystack_order(
        session,
        transaction,
    )

    if not fulfilled_order:
        raise AppError(
            "Payment was verified, but the booking could not be completed. "
            "Please contact support.",
            status_code=409,
        )

    return fulfilled_order

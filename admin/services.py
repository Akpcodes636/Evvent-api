
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy.orm import selectinload
from sqlmodel import Session, func, select

from admin.schema import DashboardStats, FinanceStats, OrderStats
from core.exceptions import AppError
from logger import logger
from model.booking import (
    Order,
    OrderStatus,
    Payment,
    PaymentStatus,
    Payout,
    PayoutStatus,
)
from model.event import Event, EventStatus, TicketType
from model.user import AccountType, User
from utils.paystack import (
    create_transfer_recipient,
    initiate_transfer,
    resolve_account,
    verify_transfer,
)



def _scoped_event_ids(
    session: Session,
    user: User,
) -> list[UUID] | None:
    """
    Return the event IDs the current user is allowed to manage.

    - Admins have unrestricted access and return None.
    - Hosts only have access to events they own.
    """
    if user.account_type == AccountType.admin:
        return None

    return list(
        session.exec(
            select(Event.uuid).where(Event.organizer_id == user.uuid)
        ).all()
    )


def _sum_orders(
    session: Session,
    event_ids: list[UUID] | None,
    status: OrderStatus,
) -> int:
    """Calculate the total order amount for the given events and status."""
    query = select(
        func.coalesce(func.sum(Order.total_amount), 0)
    ).where(
        Order.status == status
    )

    if event_ids is not None:
        if not event_ids:
            return 0

        query = query.where(Order.event_id.in_(event_ids))

    return session.exec(query).one()


def _sum_commission(
    session: Session,
    event_ids: list[UUID],
) -> int:
    """Total recorded platform commission from completed payments."""
    if not event_ids:
        return 0

    return session.exec(
        select(func.coalesce(func.sum(Payment.admin_commission), 0))
        .join(Order, Payment.order_id == Order.uuid)
        .where(
            Order.event_id.in_(event_ids),
            Payment.status == PaymentStatus.completed,
            Order.status == OrderStatus.completed,
        )
    ).one()


def _sum_completed_payments(
    session: Session,
    event_ids: list[UUID],
) -> int:
    """Total gross revenue from completed payments for an organizer."""
    if not event_ids:
        return 0

    return session.exec(
        select(func.coalesce(func.sum(Payment.amount), 0))
        .join(Order, Payment.order_id == Order.uuid)
        .where(
            Order.event_id.in_(event_ids),
            Order.status == OrderStatus.completed,
            Payment.status == PaymentStatus.completed,
        )
    ).one()

def get_dashboard_stats(
    session: Session,
    user: User,
) -> DashboardStats:
    """Return dashboard statistics for an admin or host."""
    event_ids = _scoped_event_ids(session, user)

    event_query = select(Event)

    if event_ids is not None:
        event_query = event_query.where(
            Event.organizer_id == user.uuid
        )

    events = session.exec(event_query).all()

    now = datetime.utcnow()

    active_events = sum(
        1
        for event in events
        if event.status == EventStatus.published
    )

    upcoming_events = sum(
        1
        for event in events
        if (
            event.status == EventStatus.published
            and event.event_date > now
        )
    )

    event_ids_for_stats = [event.uuid for event in events]

    tickets_sold = 0

    if event_ids_for_stats:
        tickets_sold = session.exec(
            select(
                func.coalesce(
                    func.sum(TicketType.sold_quantity),
                    0,
                )
            ).where(
                TicketType.event_id.in_(event_ids_for_stats)
            )
        ).one()

    return DashboardStats(
        total_events=len(events),
        active_events=active_events,
        upcoming_events=upcoming_events,
        total_tickets_sold=tickets_sold,
        total_revenue=_sum_orders(
            session,
            event_ids_for_stats,
            OrderStatus.completed,
        ),
    )


def get_order_stats(
    session: Session,
    user: User,
) -> OrderStats:
    """Return order statistics for an admin or host."""
    event_ids = _scoped_event_ids(session, user)

    if event_ids is not None and not event_ids:
        return OrderStats(
            total_orders=0,
            pending_orders=0,
            completed_orders=0,
            refunded_orders=0,
            free_orders=0,
        )

    query = select(Order)

    if event_ids is not None:
        query = query.where(
            Order.event_id.in_(event_ids)
        )

    orders = session.exec(query).all()

    return OrderStats(
        total_orders=len(orders),
        pending_orders=sum(
            1
            for order in orders
            if order.status == OrderStatus.pending
        ),
        completed_orders=sum(
            1
            for order in orders
            if order.status == OrderStatus.completed
        ),
        refunded_orders=sum(
            1
            for order in orders
            if order.status == OrderStatus.refunded
        ),
        free_orders=sum(
            1
            for order in orders
            if order.is_free
        ),
    )


def list_orders(
    session: Session,
    user: User,
    *,
    status: OrderStatus | None = None,
) -> list[Order]:
    """List orders belonging to the admin or the host's events."""
    event_ids = _scoped_event_ids(session, user)

    if event_ids is not None and not event_ids:
        return []

    query = select(Order)

    if event_ids is not None:
        query = query.where(
            Order.event_id.in_(event_ids)
        )

    if status is not None:
        query = query.where(
            Order.status == status
        )

    # Load related rows up front instead of running extra queries per order
    query = query.options(
        selectinload(Order.event),
        selectinload(Order.user),
        selectinload(Order.attendees),
    ).order_by(
        Order.created_at.desc()
    )

    return list(session.exec(query).all())


def get_finance_stats(
    session: Session,
    user: User,
) -> FinanceStats:
    """Return financial statistics for an admin or host."""
    event_ids = _scoped_event_ids(session, user)

    pending = _sum_orders(
        session,
        event_ids,
        OrderStatus.pending,
    )

    if user.account_type == AccountType.admin:
        # Preserve the existing admin finance calculation for now.
        total_revenue = _sum_orders(
            session,
            event_ids,
            OrderStatus.completed,
        )

        payouts = session.exec(
            select(func.coalesce(func.sum(Payout.amount), 0))
            .where(Payout.status == PayoutStatus.paid)
        ).one()

        available_balance = total_revenue - payouts

    else:
        # Organizer earnings are based on completed payments.
        total_revenue = _sum_completed_payments(
            session,
            event_ids,
        )

        commission = _sum_commission(
            session,
            event_ids,
        )

        # These statuses represent money already paid or reserved.
        reserved_statuses = [
            PayoutStatus.pending,
            PayoutStatus.approved,
            PayoutStatus.processing,
            PayoutStatus.paid,
        ]

        payouts = session.exec(
            select(func.coalesce(func.sum(Payout.amount), 0))
            .where(
                Payout.organizer_id == user.uuid,
                Payout.status.in_(reserved_statuses),
            )
        ).one()

        available_balance = total_revenue - commission - payouts

    if event_ids is not None:
        total_events = len(event_ids)
    else:
        total_events = session.exec(
            select(func.count()).select_from(Event)
        ).one()

    return FinanceStats(
        total_revenue=total_revenue,
        available_balance=available_balance,
        pending=pending,
        total_events=total_events,
    )

def list_payouts(
    session: Session,
    user: User,
) -> list[Payout]:
    """List payouts visible to the current user."""
    query = select(Payout)

    if user.account_type != AccountType.admin:
        query = query.where(
            Payout.organizer_id == user.uuid
        )

    query = query.order_by(
        Payout.created_at.desc()
    )

    return list(session.exec(query).all())



def request_organizer_payout(
    session: Session,
    user: User,
    *,
    amount: int,
) -> Payout:
    """
    Create a payout request for the authenticated organizer.

    The organizer's user row is locked while calculating the balance
    and creating the payout, preventing concurrent requests from
    reserving the same funds.
    """

    # Validate the amount at the service layer as well.
    if amount <= 0:
        raise AppError(
            "Payout amount must be greater than zero",
            status_code=400,
        )

    try:
        # Lock and refresh the organizer row.
        organizer = session.exec(
            select(User)
            .where(User.uuid == user.uuid)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not organizer:
            raise AppError(
                "Organizer account not found",
                status_code=404,
            )

        if organizer.account_type not in (
            AccountType.individual,
            AccountType.organization,
        ):
            raise AppError(
                "Only organizers can request payouts",
                status_code=403,
            )

        # Require previously resolved and saved bank details.
        if not all((
            organizer.bank_name,
            organizer.bank_code,
            organizer.bank_account_number,
            organizer.bank_account_name,
        )):
            raise AppError(
                "Please add your bank account before requesting a payout",
                status_code=400,
            )

        # Require an administrator to have verified the bank account first.
        if organizer.bank_verification_status != "verified":
            raise AppError(
                "Your bank account must be verified by an administrator "
                "before you can request a payout",
                status_code=400,
            )

        # Calculate the organizer's current earnings.
        event_ids = _scoped_event_ids(session, organizer)

        total_revenue = _sum_completed_payments(
            session,
            event_ids,
        )

        commission = _sum_commission(
            session,
            event_ids,
        )

        reserved_statuses = [
            PayoutStatus.pending,
            PayoutStatus.approved,
            PayoutStatus.processing,
            PayoutStatus.paid,
        ]

        reserved_amount = session.exec(
            select(func.coalesce(func.sum(Payout.amount), 0))
            .where(
                Payout.organizer_id == organizer.uuid,
                Payout.status.in_(reserved_statuses),
            )
        ).one()

        available_balance = (
            total_revenue
            - commission
            - reserved_amount
        )

        if amount > available_balance:
            raise AppError(
                "Insufficient available balance for this payout request",
                status_code=400,
            )

        # Snapshot the verified bank details.
        payout = Payout(
            organizer_id=organizer.uuid,
            event_id=None,
            amount=amount,
            status=PayoutStatus.pending,
            bank_name=organizer.bank_name,
            bank_code=organizer.bank_code,
            bank_account_number=organizer.bank_account_number,
            bank_account_name=organizer.bank_account_name,
            bank_verified_at=organizer.bank_verified_at,
            bank_verified_by=organizer.bank_verified_by,
        )

        session.add(payout)
        session.commit()
        session.refresh(payout)

        return payout

    except Exception:
        session.rollback()
        raise

def approve_payout(
    session: Session,
    payout_id: UUID,
    *,
    admin: User,
) -> Payout:
    """Approve a pending payout request."""

    try:
        if admin.account_type != AccountType.admin:
            raise AppError(
                "Only administrators can approve payouts",
                status_code=403,
            )

        payout = session.exec(
            select(Payout)
            .where(Payout.uuid == payout_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not payout:
            raise AppError(
                "Payout not found",
                status_code=404,
            )

        if payout.status != PayoutStatus.pending:
            raise AppError(
                "Only pending payouts can be approved",
                status_code=400,
            )

        now = datetime.utcnow()

        payout.status = PayoutStatus.approved
        payout.approved_by = admin.uuid
        payout.approved_at = now
        payout.updated_at = now

        session.add(payout)
        session.commit()
        session.refresh(payout)

        return payout

    except Exception:
        session.rollback()
        raise

def reject_payout(
    session: Session,
    payout_id: UUID,
    *,
    reason: str,
) -> Payout:
    """Reject a pending payout request."""

    try:
        payout = session.exec(
            select(Payout)
            .where(Payout.uuid == payout_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not payout:
            raise AppError(
                "Payout not found",
                status_code=404,
            )

        if payout.status != PayoutStatus.pending:
            raise AppError(
                "Only pending payouts can be rejected",
                status_code=400,
            )

        reason = reason.strip()

        if len(reason) < 5:
            raise AppError(
                "Please provide a meaningful rejection reason",
                status_code=400,
            )

        now = datetime.utcnow()

        payout.status = PayoutStatus.rejected
        payout.failure_reason = reason
        payout.updated_at = now

        session.add(payout)
        session.commit()
        session.refresh(payout)

        return payout

    except Exception:
        session.rollback()
        raise

def list_hosts(session: Session) -> list[User]:
    """Return all individual and organization accounts (non-admin users)."""
    return list(
        session.exec(
            select(User).where(
                User.account_type.in_([AccountType.individual, AccountType.organization])
            )
        ).all()
    )


def get_host(
    session: Session,
    host_id: UUID,
) -> User:
    """Return an individual or organization account by ID."""
    host = session.get(User, host_id)

    if not host or host.account_type == AccountType.admin:
        raise AppError(
            "Host not found",
            status_code=404,
        )

    return host


def list_bank_verifications(
    session: Session,
    *,
    status: str | None = None,
) -> list[User]:
    """
    List organizers' bank accounts for admin review.

    Pass ``status`` (e.g. "pending") to filter by verification state.
    Accounts that have never submitted bank details are excluded.
    """
    query = select(User).where(
        User.account_type.in_(
            [AccountType.individual, AccountType.organization]
        ),
        User.bank_account_number.is_not(None),
    )

    if status is not None:
        query = query.where(User.bank_verification_status == status)

    query = query.order_by(User.bank_submitted_at.desc())

    return list(session.exec(query).all())


def verify_host_bank_account(
    session: Session,
    host_id: UUID,
    *,
    admin: User,
) -> User:
    """
    Verify an organizer's bank account through Paystack.

    Re-resolves the saved account number against Paystack to confirm it is
    still valid, refreshes the resolved account name, and records who
    approved it. Only then can the organizer request a payout.
    """
    if admin.account_type != AccountType.admin:
        raise AppError(
            "Only administrators can verify bank accounts",
            status_code=403,
        )

    host = get_host(session, host_id)

    if not all((host.bank_code, host.bank_account_number)):
        raise AppError(
            "This organizer has not submitted bank details",
            status_code=400,
        )

    # Confirm the account with Paystack at approval time.
    account = resolve_account(
        host.bank_account_number,
        host.bank_code,
    )

    now = datetime.utcnow()

    host.bank_name = account["bank_name"]
    host.bank_code = account["bank_code"]
    host.bank_account_number = account["bank_account_number"]
    host.bank_account_name = account["bank_account_name"]

    host.bank_verification_status = "verified"
    host.bank_verified_at = now
    host.bank_verified_by = admin.uuid
    host.bank_rejection_reason = None
    host.updated_at = now

    session.add(host)
    session.commit()
    session.refresh(host)

    logger.info(
        "Admin %s verified bank account for organizer %s",
        admin.uuid,
        host.uuid,
    )

    return host


def reject_host_bank_account(
    session: Session,
    host_id: UUID,
    *,
    admin: User,
    reason: str,
) -> User:
    """Reject an organizer's submitted bank account with a reason."""
    if admin.account_type != AccountType.admin:
        raise AppError(
            "Only administrators can reject bank accounts",
            status_code=403,
        )

    reason = reason.strip()

    if len(reason) < 5:
        raise AppError(
            "Please provide a meaningful rejection reason",
            status_code=400,
        )

    host = get_host(session, host_id)

    if not host.bank_account_number:
        raise AppError(
            "This organizer has not submitted bank details",
            status_code=400,
        )

    now = datetime.utcnow()

    host.bank_verification_status = "rejected"
    host.bank_rejection_reason = reason
    host.bank_verified_at = None
    host.bank_verified_by = None
    host.updated_at = now

    session.add(host)
    session.commit()
    session.refresh(host)

    logger.info(
        "Admin %s rejected bank account for organizer %s",
        admin.uuid,
        host.uuid,
    )

    return host



def initiate_payout_transfer(
    session: Session,
    payout_id: UUID,
    *,
    admin: User,
) -> Payout:
    """
    Initiate an approved organizer payout through Paystack.

    The payout is committed as processing before the transfer request.
    Uncertain outcomes must be reconciled using the saved reference.
    Never blindly retry a transfer.
    """

    if admin.account_type != AccountType.admin:
        raise AppError(
            "Only administrators can initiate payouts",
            status_code=403,
        )

    payout = session.get(Payout, payout_id)

    if not payout:
        raise AppError("Payout not found", status_code=404)

    if payout.status != PayoutStatus.approved:
        raise AppError(
            "Only approved payouts can be initiated",
            status_code=400,
        )

    if not all((
        payout.bank_name,
        payout.bank_code,
        payout.bank_account_number,
        payout.bank_account_name,
    )):
        raise AppError(
            "The payout does not have complete verified bank details",
            status_code=400,
        )

    # Create the recipient if one has not already been saved.
    # This does not initiate a transfer.
    recipient_code = payout.paystack_recipient_code

    if not recipient_code:
        recipient_code = create_transfer_recipient(
            name=payout.bank_account_name,
            account_number=payout.bank_account_number,
            bank_code=payout.bank_code,
        )

    # Reserve the payout and persist its unique reference.
    try:
        locked_payout = session.exec(
            select(Payout)
            .where(Payout.uuid == payout_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not locked_payout:
            raise AppError(
                "Payout not found",
                status_code=404,
            )

        if locked_payout.status != PayoutStatus.approved:
            raise AppError(
                "This payout has already been processed or is no longer approved",
                status_code=409,
            )

        if locked_payout.transfer_reference:
            raise AppError(
                "This payout already has a transfer reference. "
                "Reconcile its status before proceeding.",
                status_code=409,
            )

        reference = f"payout_{uuid4().hex}"
        now = datetime.utcnow()

        locked_payout.paystack_recipient_code = (
            locked_payout.paystack_recipient_code or recipient_code
        )
        locked_payout.transfer_reference = reference
        locked_payout.status = PayoutStatus.processing
        locked_payout.processing_at = now
        locked_payout.failure_reason = None
        locked_payout.updated_at = now

        # Capture everything needed before committing.
        # Do not refresh the ORM object before the Paystack request.
        amount_kobo = locked_payout.amount
        saved_recipient_code = locked_payout.paystack_recipient_code
        saved_reference = locked_payout.transfer_reference
        saved_payout_uuid = locked_payout.uuid

        session.add(locked_payout)
        session.commit()

    except Exception:
        session.rollback()
        raise

    # The database transaction is now closed.
    # If this call has an uncertain outcome, leave the payout processing
    # and reconcile using saved_reference. Never generate another reference.
    transfer_data = initiate_transfer(
        amount=amount_kobo,
        recipient_code=saved_recipient_code,
        reference=saved_reference,
        reason=f"Organizer payout {saved_payout_uuid}",
    )

    transfer_code = transfer_data.get("transfer_code")

    if not transfer_code:
        raise AppError(
            "Paystack did not return a transfer code. "
            "Manual reconciliation is required.",
            status_code=502,
        )

    # Persist the transfer code. A webhook may already have updated
    # the payout status while the Paystack request was in progress.
    try:
        final_payout = session.exec(
            select(Payout)
            .where(Payout.uuid == payout_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not final_payout:
            raise AppError(
                "Payout record disappeared during transfer processing",
                status_code=500,
            )

        if final_payout.transfer_reference != saved_reference:
            raise AppError(
                "Payout transfer reference changed unexpectedly",
                status_code=409,
            )

        if (
            final_payout.transfer_code
            and final_payout.transfer_code != transfer_code
        ):
            raise AppError(
                "Transfer code mismatch. Manual reconciliation is required.",
                status_code=409,
            )

        final_payout.transfer_code = (
            final_payout.transfer_code or transfer_code
        )
        final_payout.updated_at = datetime.utcnow()

        session.add(final_payout)
        session.commit()
        session.refresh(final_payout)

        return final_payout

    except Exception:
        session.rollback()
        raise



def reconcile_organizer_payout(
    session: Session,
    payout_id: UUID,
    *,
    admin: User,
) -> Payout:
    """
    Reconcile an existing organizer payout against Paystack.

    This function NEVER initiates a transfer.
    It only retrieves the existing transfer using its saved reference.
    """

    if admin.account_type != AccountType.admin:
        raise AppError(
            "Only administrators can reconcile payouts",
            status_code=403,
        )

    payout = session.get(Payout, payout_id)

    if not payout:
        raise AppError("Payout not found", status_code=404)

    reference = payout.transfer_reference

    if not reference:
        raise AppError(
            "This payout has no Paystack transfer reference",
            status_code=400,
        )

    # Retrieve the existing transfer. No money is sent here.
    transfer_data = verify_transfer(reference)

    if transfer_data is None:
        raise AppError(
            "Paystack could not find this transfer. "
            "Do not initiate another transfer until its outcome is investigated.",
            status_code=409,
        )

    # Verify that the returned transfer belongs to this payout.
    if transfer_data.get("reference") != reference:
        raise AppError(
            "Paystack returned an unexpected transfer reference",
            status_code=409,
        )

    if transfer_data.get("amount") != payout.amount:
        raise AppError(
            "Paystack transfer amount does not match the payout",
            status_code=409,
        )

    if transfer_data.get("currency") != "NGN":
        raise AppError(
            "Paystack transfer currency does not match NGN",
            status_code=409,
        )

    transfer_code = transfer_data.get("transfer_code")

    if not isinstance(transfer_code, str) or not transfer_code:
        raise AppError(
            "Paystack returned no valid transfer code",
            status_code=409,
        )

    provider_status = transfer_data.get("status")

    status_mapping = {
        "success": PayoutStatus.paid,
        "failed": PayoutStatus.failed,
        "reversed": PayoutStatus.reversed,
    }

    # Pending and other non-terminal statuses must not be treated as paid.
    new_status = status_mapping.get(provider_status)

    if new_status is None:
        raise AppError(
            f"Transfer is still awaiting final confirmation. "
            f"Paystack status: {provider_status}",
            status_code=409,
        )

    try:
        locked_payout = session.exec(
            select(Payout)
            .where(Payout.uuid == payout_id)
            .execution_options(populate_existing=True)
            .with_for_update()
        ).first()

        if not locked_payout:
            raise AppError("Payout not found", status_code=404)

        if locked_payout.transfer_reference != reference:
            raise AppError(
                "Payout reference changed during reconciliation",
                status_code=409,
            )

        if (
            locked_payout.transfer_code
            and locked_payout.transfer_code != transfer_code
        ):
            raise AppError(
                "Paystack transfer code does not match the saved payout record",
                status_code=409,
            )

        # Protect against overwriting a terminal state with an older response.
        if locked_payout.status in (
            PayoutStatus.paid,
            PayoutStatus.failed,
            PayoutStatus.reversed,
        ):
            if locked_payout.status != new_status:
                raise AppError(
                    "Paystack status conflicts with the existing payout status. "
                    "Manual investigation is required.",
                    status_code=409,
                )

            return locked_payout

        if locked_payout.status != PayoutStatus.processing:
            raise AppError(
                "Only processing payouts can be reconciled",
                status_code=409,
            )

        now = datetime.utcnow()

        locked_payout.transfer_code = transfer_code
        locked_payout.status = new_status

        if new_status == PayoutStatus.paid:
            locked_payout.paid_at = locked_payout.paid_at or now
            locked_payout.failure_reason = None

        elif new_status == PayoutStatus.failed:
            locked_payout.failure_reason = (
                transfer_data.get("reason")
                or "Paystack reported that the transfer failed."
            )[:500]

        elif new_status == PayoutStatus.reversed:
            locked_payout.reversed_at = (
                locked_payout.reversed_at or now
            )
            locked_payout.failure_reason = (
                transfer_data.get("reason")
                or "Paystack reported that the transfer was reversed."
            )[:500]

        locked_payout.updated_at = now

        session.add(locked_payout)
        session.commit()
        session.refresh(locked_payout)

        logger.info(
            "Payout %s reconciled against Paystack. Status: %s",
            locked_payout.uuid,
            locked_payout.status.value,
        )

        return locked_payout

    except Exception:
        session.rollback()
        raise

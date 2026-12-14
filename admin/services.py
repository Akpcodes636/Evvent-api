
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import selectinload
from sqlmodel import Session, func, select

from admin.schema import DashboardStats, FinanceStats, OrderStats
from core.exceptions import AppError
from model.booking import Order, OrderStatus, Payment, Payout, PayoutStatus
from model.event import Event, EventStatus, TicketType
from model.user import AccountType, User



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
                "Please add and verify your bank account before requesting a payout",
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


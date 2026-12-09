
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlmodel import Session

from admin.schema import (
    AdminEventListItem,
    AdminOrderListItem,
    DashboardStats,
    FinanceStats,
    HostListItem,
    HostUpdate,
    OrderListItem,
    OrderStats,
    PayoutCreate,
    PayoutListItem,
    PayoutStatusUpdate,
)
from admin.services import (
    create_payout,
    get_dashboard_stats,
    get_finance_stats,
    get_host,
    get_order_stats,
    list_hosts,
    list_orders,
    list_payouts,
    update_payout_status,
)
from auth.dependencies import require_roles, require_super_admin
from auth.schema import (
    AdminChangePasswordRequest,
    AdminSetPasswordRequest,
    MessageResponse,
    UserResponse,
)
from auth.services import (
    change_password,
    list_admins,
    set_admin_password,
    update_profile,
)
from booking.schema import AttendeeDetailResponse
from booking.services import cancel_booking, get_booking
from database.session import get_session
from event.services import list_events
from logger import logger
from model.booking import Order, OrderStatus
from model.event import EventStatus
from model.user import AccountType, User


router = APIRouter(
    prefix="/admin",
    tags=["Admin Dashboard"],
)

organizer_router = APIRouter(
    prefix="/organizer",
    tags=["Organizer Dashboard"],
)

_dashboard_roles = require_roles(
    AccountType.admin,
    AccountType.individual,
    AccountType.organization,
)

_admin_only = require_roles(
    AccountType.admin,
)

_organizer_only = require_roles(
    AccountType.individual,
    AccountType.organization,
)


@router.get(
    "/dashboard",
    response_model=DashboardStats,
)
def dashboard(
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> DashboardStats:
    return get_dashboard_stats(
        session,
        current_user,
    )


@router.get(
    "/events",
    response_model=list[AdminEventListItem],
)
def manage_events(
    search: str | None = None,
    status: EventStatus | None = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> list[AdminEventListItem]:

    host_id = (
        None
        if current_user.account_type == AccountType.admin
        else current_user.uuid
    )

    events = list_events(
        session,
        search=search,
        status=status,
        host_id=host_id,
    )

    return [
        AdminEventListItem(
            uuid=event.uuid,
            title=event.title,
            date=event.event_date,
            status=event.status,
            tickets_sold=sum(
                ticket.sold_quantity
                for ticket in event.ticket_types
            ),
            featured=event.featured,
        )
        for event in events
    ]


@router.get(
    "/orders/stats",
    response_model=OrderStats,
)
def order_stats(
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> OrderStats:
    return get_order_stats(
        session,
        current_user,
    )


def _order_fields(order: Order) -> dict:
    return {
        "order_id": order.uuid,
        "event": order.event.title,
        "buyer": f"{order.user.first_name} {order.user.last_name}",
        "tickets": order.quantity,
        "total": order.total_amount,
        "type": "free" if order.is_free else "paid",
        "status": order.status,
        "date": order.created_at,
    }


def _admin_order_item(order: Order) -> AdminOrderListItem:
    return AdminOrderListItem(
        **_order_fields(order),
        attendees=[
            AttendeeDetailResponse.model_validate(attendee)
            for attendee in sorted(order.attendees, key=lambda a: a.ticket_index)
        ],
    )


@router.get(
    "/orders",
    response_model=list[AdminOrderListItem],
)
def manage_orders(
    status: OrderStatus | None = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> list[AdminOrderListItem]:
    """List orders, each with the attendees under its buyer."""
    return [
        _admin_order_item(order)
        for order in list_orders(session, current_user, status=status)
    ]


@router.get(
    "/orders/{order_id}",
    response_model=AdminOrderListItem,
)
def get_order(
    order_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> AdminOrderListItem:
    return _admin_order_item(get_booking(session, current_user, order_id))


@router.post(
    "/orders/{order_id}/refund",
    response_model=AdminOrderListItem,
)
def refund_order(
    order_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> AdminOrderListItem:

    order = cancel_booking(
        session,
        current_user,
        order_id,
    )

    logger.info(
        "User %s refunded order %s",
        current_user.uuid,
        order_id,
    )

    return _admin_order_item(order)


@router.get(
    "/finance",
    response_model=FinanceStats,
)
def finance(
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> FinanceStats:
    return get_finance_stats(
        session,
        current_user,
    )


@router.get(
    "/finance/payouts",
    response_model=list[PayoutListItem],
)
def payouts(
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> list[PayoutListItem]:

    return [
        PayoutListItem(
            uuid=payout.uuid,
            date=payout.created_at,
            event=(
                payout.event.title
                if payout.event
                else None
            ),
            amount=payout.amount,
            status=payout.status,
        )
        for payout in list_payouts(
            session,
            current_user,
        )
    ]


@router.post(
    "/finance/payouts",
    response_model=PayoutListItem,
)
def create_payout_endpoint(
    data: PayoutCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:

    payout = create_payout(
        session,
        **data.model_dump(),
    )

    logger.info(
        "Admin %s created payout %s for host %s",
        current_user.uuid,
        payout.uuid,
        data.host_id,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=(
            payout.event.title
            if payout.event
            else None
        ),
        amount=payout.amount,
        status=payout.status,
    )


@router.patch(
    "/finance/payouts/{payout_id}",
    response_model=PayoutListItem,
)
def update_payout_status_endpoint(
    payout_id: UUID,
    data: PayoutStatusUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:

    payout = update_payout_status(
        session,
        payout_id,
        status=data.status,
    )

    logger.info(
        "Admin %s set payout %s status to %s",
        current_user.uuid,
        payout_id,
        data.status,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=(
            payout.event.title
            if payout.event
            else None
        ),
        amount=payout.amount,
        status=payout.status,
    )


@router.get(
    "/hosts",
    response_model=list[HostListItem],
)
def get_hosts(
    session: Session = Depends(get_session),
    _: User = Depends(_admin_only),
) -> list[HostListItem]:

    return [
        HostListItem.model_validate(host)
        for host in list_hosts(session)
    ]


@router.get(
    "/hosts/{host_id}",
    response_model=HostListItem,
)
def get_host_endpoint(
    host_id: UUID,
    session: Session = Depends(get_session),
    _: User = Depends(_admin_only),
) -> HostListItem:

    return HostListItem.model_validate(
        get_host(
            session,
            host_id,
        )
    )


@router.patch(
    "/hosts/{host_id}",
    response_model=HostListItem,
)
def update_host_endpoint(
    host_id: UUID,
    data: HostUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> HostListItem:

    host = get_host(
        session,
        host_id,
    )

    host = update_profile(
        session,
        host,
        **data.model_dump(),
    )

    logger.info(
        "Admin %s updated host %s",
        current_user.uuid,
        host_id,
    )

    return HostListItem.model_validate(host)


# ---------------------------------------------------------------------------
# Admin passwords
# ---------------------------------------------------------------------------

@router.patch(
    "/me/password",
    response_model=MessageResponse,
)
def change_own_admin_password(
    data: AdminChangePasswordRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> MessageResponse:
    """Change your own admin password. Requires the current password."""
    change_password(
        session,
        current_user,
        current_password=data.current_password,
        new_password=data.new_password,
    )
    logger.info("Admin %s changed their password", current_user.uuid)
    return MessageResponse(message="Password updated successfully")


@router.get(
    "/admins",
    response_model=list[UserResponse],
)
def get_admins(
    session: Session = Depends(get_session),
    _: User = Depends(require_super_admin),
) -> list[UserResponse]:
    """List admin accounts. Super admin only."""
    return [UserResponse.model_validate(admin) for admin in list_admins(session)]


@router.patch(
    "/admins/{admin_id}/password",
    response_model=MessageResponse,
)
def set_admin_password_endpoint(
    admin_id: UUID,
    data: AdminSetPasswordRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(require_super_admin),
) -> MessageResponse:
    """Set another admin's password. Super admin only."""
    set_admin_password(session, admin_id, new_password=data.new_password)
    logger.info(
        "Super admin %s changed the password of admin %s",
        current_user.uuid,
        admin_id,
    )
    return MessageResponse(message="Admin password updated successfully")


# ---------------------------------------------------------------------------
# Organizer dashboard
# ---------------------------------------------------------------------------

@organizer_router.get(
    "/summary",
    response_model=FinanceStats,
)
def organizer_summary(
    session: Session = Depends(get_session),
    current_user: User = Depends(_organizer_only),
) -> FinanceStats:
    """
    Totals for the organizer's own events. Amounts are in naira.

    - `total_revenue`: completed orders, before commission
    - `available_balance`: revenue minus commission and all payouts
    - `pending`: value of orders still awaiting payment
    """
    return get_finance_stats(session, current_user)


@organizer_router.get(
    "/orders",
    response_model=list[OrderListItem],
)
def organizer_orders(
    status: OrderStatus | None = None,
    session: Session = Depends(get_session),
    current_user: User = Depends(_organizer_only),
) -> list[OrderListItem]:
    """Orders for all of the organizer's own events. `total` is in naira."""
    return [
        OrderListItem(**_order_fields(order))
        for order in list_orders(session, current_user, status=status)
    ]

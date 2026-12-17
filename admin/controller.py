
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session

from admin.schema import (
    AdminEventListItem,
    AdminOrderListItem,
    BankRejectionRequest,
    BankVerificationItem,
    DashboardStats,
    FinanceStats,
    HostListItem,
    HostUpdate,
    OrderListItem,
    OrderStats,
    PayoutListItem,
    PayoutRejectionRequest,
    OrganizerPayoutRequest,
)
from admin.services import (
    approve_payout,
    initiate_payout_transfer,
    reconcile_organizer_payout,
    reject_payout,
    get_dashboard_stats,
    get_finance_stats,
    get_host,
    get_order_stats,
    list_hosts,
    list_orders,
    list_payouts,
    request_organizer_payout,
    verify_host_bank_account,
    reject_host_bank_account,
    list_bank_verifications,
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
from booking.services import get_booking
from database.session import get_session
from event.services import list_events_paginated
from logger import logger
from model.booking import Order, OrderStatus
from model.event import EventStatus
from model.user import AccountType, User
from utils.pagination import Page, PageNum, PageSize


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

# Read-only organizer dashboard views are also available to admins, who see
# a platform-wide view (get_finance_stats / list_orders / list_payouts all
# scope by role).
_organizer_or_admin = require_roles(
    AccountType.admin,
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
    response_model=Page[AdminEventListItem],
)
def manage_events(
    search: str | None = None,
    status: EventStatus | None = None,
    page: int = PageNum,
    page_size: int = PageSize,
    session: Session = Depends(get_session),
    current_user: User = Depends(_dashboard_roles),
) -> Page[AdminEventListItem]:

    host_id = (
        None
        if current_user.account_type == AccountType.admin
        else current_user.uuid
    )

    events, total = list_events_paginated(
        session,
        page_num=page,
        page_size=page_size,
        search=search,
        status=status,
        host_id=host_id,
    )

    items = [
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

    return Page.build(items, total=total, page=page, page_size=page_size)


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
    current_user: User = Depends(_admin_only),
):
    """
    Refund processing is temporarily unavailable.

    A real refund must be confirmed by the payment provider
    before the order and payment records are updated.
    """
    raise HTTPException(
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        detail=(
            "Refund processing is not yet implemented. "
            "No money has been refunded and no booking status was changed."
        ),
    )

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
    "/finance/payouts/{payout_id}/approve",
    response_model=PayoutListItem,
)
def approve_payout_endpoint(
    payout_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:

    payout = approve_payout(
        session,
        payout_id,
        admin=current_user,
    )

    logger.info(
        "Admin %s approved payout %s",
        current_user.uuid,
        payout.uuid,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=None,
        amount=payout.amount,
        status=payout.status,
    )



@router.post(
    "/finance/payouts/{payout_id}/transfer",
    response_model=PayoutListItem,
)
def initiate_payout_transfer_endpoint(
    payout_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:
    """
    Initiate an approved organizer payout through Paystack.

    Only administrators can initiate transfers.
    """

    payout = initiate_payout_transfer(
        session,
        payout_id,
        admin=current_user,
    )

    logger.info(
        "Admin %s initiated transfer for payout %s. Reference: %s",
        current_user.uuid,
        payout.uuid,
        payout.transfer_reference,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=None,
        amount=payout.amount,
        status=payout.status,
    )



@router.post(
    "/finance/payouts/{payout_id}/reject",
    response_model=PayoutListItem,
)
def reject_payout_endpoint(
    payout_id: UUID,
    data: PayoutRejectionRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:

    payout = reject_payout(
        session,
        payout_id,
        reason=data.reason,
    )

    logger.info(
        "Admin %s rejected payout %s",
        current_user.uuid,
        payout.uuid,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=None,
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
# Admin bank-account verification
# ---------------------------------------------------------------------------

@router.get(
    "/bank-verifications",
    response_model=list[BankVerificationItem],
)
def get_bank_verifications(
    status: str | None = None,
    session: Session = Depends(get_session),
    _: User = Depends(_admin_only),
) -> list[BankVerificationItem]:
    """
    Organizers' bank accounts for review. Pass `?status=pending` to filter
    (pending | verified | rejected).
    """
    return [
        BankVerificationItem.model_validate(host)
        for host in list_bank_verifications(session, status=status)
    ]


@router.post(
    "/bank-verifications/{host_id}/verify",
    response_model=BankVerificationItem,
)
def verify_bank_account_endpoint(
    host_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> BankVerificationItem:
    """Confirm an organizer's bank account with Paystack and mark it verified."""
    host = verify_host_bank_account(session, host_id, admin=current_user)
    return BankVerificationItem.model_validate(host)


@router.post(
    "/bank-verifications/{host_id}/reject",
    response_model=BankVerificationItem,
)
def reject_bank_account_endpoint(
    host_id: UUID,
    data: BankRejectionRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> BankVerificationItem:
    """Reject an organizer's submitted bank account with a reason."""
    host = reject_host_bank_account(
        session,
        host_id,
        admin=current_user,
        reason=data.reason,
    )
    return BankVerificationItem.model_validate(host)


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
    current_user: User = Depends(_organizer_or_admin),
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
    current_user: User = Depends(_organizer_or_admin),
) -> list[OrderListItem]:
    """Orders for all of the organizer's own events. `total` is in naira."""
    return [
        OrderListItem(**_order_fields(order))
        for order in list_orders(session, current_user, status=status)
    ]


@organizer_router.post(
    "/payouts",
    response_model=PayoutListItem,
    status_code=201,
)
def organizer_request_payout(
    data: OrganizerPayoutRequest,
    session: Session = Depends(get_session),
    current_user: User = Depends(_organizer_only),
) -> PayoutListItem:
    """Request a payout from the organizer's combined event balance."""

    payout = request_organizer_payout(
        session,
        current_user,
        amount=data.amount,
    )

    logger.info(
        "Organizer %s requested payout %s",
        current_user.uuid,
        payout.uuid,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=None,
        amount=payout.amount,
        status=payout.status,
    )

@organizer_router.get(
    "/payouts",
    response_model=list[PayoutListItem],
)
def organizer_payouts(
    session: Session = Depends(get_session),
    current_user: User = Depends(_organizer_or_admin),
) -> list[PayoutListItem]:
    """List payout requests belonging to the authenticated organizer."""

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
        for payout in list_payouts(session, current_user)
    ]


@router.post(
    "/finance/payouts/{payout_id}/reconcile",
    response_model=PayoutListItem,
)
def reconcile_organizer_payout_endpoint(
    payout_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> PayoutListItem:
    """
    Reconcile an existing payout against Paystack.

    This endpoint does not initiate a transfer.
    """

    payout = reconcile_organizer_payout(
        session,
        payout_id,
        admin=current_user,
    )

    logger.info(
        "Admin %s reconciled payout %s. Status: %s",
        current_user.uuid,
        payout.uuid,
        payout.status.value,
    )

    return PayoutListItem(
        uuid=payout.uuid,
        date=payout.created_at,
        event=None,
        amount=payout.amount,
        status=payout.status,
    )

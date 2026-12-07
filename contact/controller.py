import time
from collections import defaultdict, deque
from threading import Lock

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response, status
from sqlmodel import Session

from auth.dependencies import require_roles
from contact.schema import (
    ContactMessageCounts,
    ContactMessageItem,
    ContactMessagePage,
    ContactMessageRequest,
    ContactMessageResponse,
    ContactMessageStatusUpdate,
)
from contact.services import (
    count_contact_messages_by_status,
    create_contact_message,
    delete_contact_message,
    get_contact_message,
    list_contact_messages,
    set_contact_message_status,
)
from core.config import settings
from core.exceptions import AppError
from logger import logger
from worker.dispatch import dispatch_email
from database.session import get_session
from model.contact import ContactMessageStatus
from model.user import AccountType, User
from worker.tasks import task_send_contact_message

router = APIRouter(prefix="/contact", tags=["Contact"])
admin_router = APIRouter(prefix="/admin/messages", tags=["Admin Dashboard"])

_admin_only = require_roles(AccountType.admin)

# Simple in-memory limit: this many messages per client per window.
# It resets on restart and isn't shared across processes, which is fine for
# keeping casual spam out of the support inbox.
_LIMIT = 5
_WINDOW_SECONDS = 60 * 60
_recent: dict[str, deque[float]] = defaultdict(deque)
_lock = Lock()

_SUCCESS = "Thanks for reaching out. We'll get back to you by email soon."


def _client_ip(request: Request) -> str:
    # Behind a proxy (e.g. Render) the real client is the first forwarded address
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _check_rate_limit(key: str) -> None:
    now = time.monotonic()
    with _lock:
        hits = _recent[key]
        while hits and now - hits[0] > _WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= _LIMIT:
            raise AppError(
                "You've sent several messages recently. Please try again later.",
                status_code=429,
            )
        hits.append(now)


@router.post("", response_model=ContactMessageResponse, status_code=status.HTTP_202_ACCEPTED)
def send_contact_message(
    data: ContactMessageRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> ContactMessageResponse:
    """
    Public "Send us a message" form. Saves the message for the admin
    dashboard and emails the support inbox in the background, with Reply-To
    set to the sender so support can just reply.
    """
    if data.website:
        # Honeypot filled in: pretend it worked so the bot moves on
        logger.info("Contact form honeypot triggered from %s", _client_ip(request))
        return ContactMessageResponse(message=_SUCCESS)

    _check_rate_limit(_client_ip(request))

    row = create_contact_message(
        session,
        full_name=data.full_name,
        email=str(data.email),
        topic=data.topic,
        message=data.message,
    )

    inbox = settings.CONTACT_INBOX_EMAIL or settings.BREVO_SENDER_EMAIL or settings.SMTP_FROM_EMAIL
    if inbox:
        dispatch_email(
            task_send_contact_message,
            inbox,
            data.full_name,
            str(data.email),
            data.topic,
            data.message,
        )
    else:
        logger.warning("No CONTACT_INBOX_EMAIL configured; contact message %s saved without email", row.uuid)

    logger.info("Contact message %s from %s saved", row.uuid, data.email)
    return ContactMessageResponse(message=_SUCCESS)


# ---------------------------------------------------------------------------
# Admin dashboard
# ---------------------------------------------------------------------------

@admin_router.get("", response_model=ContactMessagePage)
def admin_list_messages(
    status: ContactMessageStatus | None = None,
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    session: Session = Depends(get_session),
    _: User = Depends(_admin_only),
) -> ContactMessagePage:
    """Contact form messages, newest first, with per-status counts for tabs/badges."""
    rows, total = list_contact_messages(
        session, status=status, search=search, limit=limit, offset=offset
    )
    counts = count_contact_messages_by_status(session)
    return ContactMessagePage(
        items=[ContactMessageItem.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
        counts=ContactMessageCounts(**counts, total=sum(counts.values())),
    )


@admin_router.get("/{message_id}", response_model=ContactMessageItem)
def admin_get_message(
    message_id: UUID,
    session: Session = Depends(get_session),
    _: User = Depends(_admin_only),
) -> ContactMessageItem:
    """Open one message. A ``new`` message is marked ``read`` automatically."""
    row = get_contact_message(session, message_id)
    if row.status == ContactMessageStatus.new:
        row = set_contact_message_status(session, row, ContactMessageStatus.read)
    return ContactMessageItem.model_validate(row)


@admin_router.patch("/{message_id}", response_model=ContactMessageItem)
def admin_update_message(
    message_id: UUID,
    data: ContactMessageStatusUpdate,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> ContactMessageItem:
    """Set status: ``new`` (mark unread), ``read`` or ``resolved``."""
    row = set_contact_message_status(session, get_contact_message(session, message_id), data.status)
    logger.info("Admin %s set contact message %s to %s", current_user.uuid, message_id, data.status.value)
    return ContactMessageItem.model_validate(row)


@admin_router.delete("/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
def admin_delete_message(
    message_id: UUID,
    session: Session = Depends(get_session),
    current_user: User = Depends(_admin_only),
) -> Response:
    delete_contact_message(session, message_id)
    logger.info("Admin %s deleted contact message %s", current_user.uuid, message_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

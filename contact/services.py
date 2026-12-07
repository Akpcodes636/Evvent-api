from datetime import datetime
from uuid import UUID

from sqlalchemy import func, or_
from sqlmodel import Session, select

from core.exceptions import AppError
from model.contact import ContactMessage, ContactMessageStatus


def create_contact_message(
    session: Session,
    *,
    full_name: str,
    email: str,
    topic: str | None,
    message: str,
) -> ContactMessage:
    row = ContactMessage(full_name=full_name, email=email, topic=topic, message=message)
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def list_contact_messages(
    session: Session,
    *,
    status: ContactMessageStatus | None = None,
    search: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[ContactMessage], int]:
    """Newest first. ``search`` matches name, email, topic or message text."""
    filters = []
    if status is not None:
        filters.append(ContactMessage.status == status)
    if search:
        like = f"%{search.strip()}%"
        filters.append(
            or_(
                ContactMessage.full_name.ilike(like),
                ContactMessage.email.ilike(like),
                ContactMessage.topic.ilike(like),
                ContactMessage.message.ilike(like),
            )
        )

    total = session.exec(select(func.count()).select_from(ContactMessage).where(*filters)).one()
    rows = session.exec(
        select(ContactMessage)
        .where(*filters)
        .order_by(ContactMessage.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return list(rows), int(total)


def count_contact_messages_by_status(session: Session) -> dict[str, int]:
    counts = {s.value: 0 for s in ContactMessageStatus}
    for status, n in session.exec(
        select(ContactMessage.status, func.count()).group_by(ContactMessage.status)
    ).all():
        counts[str(getattr(status, "value", status))] = int(n)
    return counts


def get_contact_message(session: Session, message_id: UUID) -> ContactMessage:
    row = session.get(ContactMessage, message_id)
    if not row:
        raise AppError("Message not found", status_code=404)
    return row


def set_contact_message_status(
    session: Session, row: ContactMessage, status: ContactMessageStatus
) -> ContactMessage:
    if row.status != status:
        row.status = status
        row.updated_at = datetime.utcnow()
        session.add(row)
        session.commit()
        session.refresh(row)
    return row


def delete_contact_message(session: Session, message_id: UUID) -> None:
    session.delete(get_contact_message(session, message_id))
    session.commit()

"""
One-off fix for ticket prices that were saved in naira instead of kobo.

Before the API switched to naira, the frontend was already sending naira
(5000 for ₦5,000), but the backend stored it as kobo, so the ticket charged
₦50. This script multiplies those prices by 100.

It also recalculates ``total_amount`` for *pending* paid orders on the fixed
ticket types, so a buyer who retries payment is charged the right amount.
Completed, refunded and cancelled orders are left alone: they record what was
actually paid.

There is no way to tell from the data alone whether a price was saved in naira
or kobo, so you choose the ticket types. Nothing is written unless you pass
--apply. Do NOT run it twice on the same ticket types, or their prices will be
multiplied by 100 again.

Usage (from the repository root):

    # Preview: every paid ticket type created before the naira API went live
    python -m scripts.fix_naira_ticket_prices --before 2026-12-09T15:00

    # Same, but skip one that was already entered in kobo
    python -m scripts.fix_naira_ticket_prices --before 2026-12-09T15:00 \\
        --exclude 3f1c...

    # Only specific events or ticket types
    python -m scripts.fix_naira_ticket_prices --event 9a2b... --event 77de...
    python -m scripts.fix_naira_ticket_prices --ticket-type 3f1c...

    # Every paid ticket type
    python -m scripts.fix_naira_ticket_prices --all

    # Add --apply to any of the above to write the changes
"""
import argparse
import sys
from datetime import datetime
from uuid import UUID

from sqlmodel import Session, select

from database.session import engine
from model.booking import Order, OrderStatus
from model.event import Event, TicketType


def _naira(kobo: int) -> str:
    return f"₦{kobo / 100:,.2f}"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Multiply ticket prices saved in naira by 100 so they are in kobo.",
    )
    parser.add_argument("--all", action="store_true", help="Every paid ticket type")
    parser.add_argument(
        "--before",
        type=datetime.fromisoformat,
        help="Ticket types created before this time (UTC, ISO format, e.g. 2026-12-09T15:00)",
    )
    parser.add_argument("--event", type=UUID, action="append", default=[], help="Event id (repeatable)")
    parser.add_argument("--ticket-type", type=UUID, action="append", default=[], help="Ticket type id (repeatable)")
    parser.add_argument("--exclude", type=UUID, action="append", default=[], help="Ticket type id to skip (repeatable)")
    parser.add_argument("--apply", action="store_true", help="Write the changes (default is a dry run)")

    args = parser.parse_args()
    if not (args.all or args.before or args.event or args.ticket_type):
        parser.error("choose ticket types with --before, --event, --ticket-type or --all")
    return args


def main() -> None:
    args = _parse_args()

    with Session(engine) as session:
        query = select(TicketType).where(TicketType.price > 0)
        if args.before:
            query = query.where(TicketType.created_at < args.before)
        if args.event:
            query = query.where(TicketType.event_id.in_(args.event))
        if args.ticket_type:
            query = query.where(TicketType.uuid.in_(args.ticket_type))
        if args.exclude:
            query = query.where(TicketType.uuid.not_in(args.exclude))

        ticket_types = session.exec(query.order_by(TicketType.created_at)).all()
        if not ticket_types:
            print("No matching paid ticket types.")
            return

        print("DRY RUN: nothing will be written.\n" if not args.apply else "APPLYING changes.\n")

        orders_fixed = 0
        for tt in ticket_types:
            event = session.get(Event, tt.event_id)
            new_price = tt.price * 100
            print(
                f"{tt.uuid}  {event.title if event else '?'} / {tt.name}  "
                f"(created {tt.created_at:%Y-%m-%d %H:%M})\n"
                f"    price: {_naira(tt.price)} -> {_naira(new_price)}"
            )

            pending = session.exec(
                select(Order).where(
                    Order.ticket_type_id == tt.uuid,
                    Order.status == OrderStatus.pending,
                    Order.is_free == False,  # noqa: E712
                )
            ).all()
            for order in pending:
                new_total = new_price * order.quantity
                print(f"    pending order {order.uuid}: {_naira(order.total_amount)} -> {_naira(new_total)}")
                if args.apply:
                    order.total_amount = new_total
                    session.add(order)
                orders_fixed += 1

            paid = session.exec(
                select(Order).where(
                    Order.ticket_type_id == tt.uuid,
                    Order.status != OrderStatus.pending,
                    Order.is_free == False,  # noqa: E712
                )
            ).all()
            if paid:
                print(f"    {len(paid)} completed/refunded/cancelled order(s) left unchanged")

            if args.apply:
                tt.price = new_price
                session.add(tt)

        if args.apply:
            session.commit()
            print(f"\nDone: fixed {len(ticket_types)} ticket type(s) and {orders_fixed} pending order(s).")
        else:
            print(
                f"\nWould fix {len(ticket_types)} ticket type(s) and {orders_fixed} pending order(s). "
                "Re-run with --apply to write."
            )


if __name__ == "__main__":
    sys.exit(main())

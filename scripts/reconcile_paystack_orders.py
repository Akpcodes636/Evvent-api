"""
Check pending orders of any age against Paystack and complete the paid ones.

Lists the paid orders by default. With --apply it completes them, which also
emails the attendees and organizers.

Usage (from the repository root):
    python -m scripts.reconcile_paystack_orders
    python -m scripts.reconcile_paystack_orders --apply
"""
import sys

from sqlmodel import Session

from booking.services import pending_paystack_references, reconcile_reference
from core.exceptions import AppError
from database.session import engine
from utils.paystack import fetch_transaction


def main() -> None:
    apply = "--apply" in sys.argv[1:]

    with Session(engine) as session:
        references = pending_paystack_references(session)

    for reference in references:
        try:
            if apply:
                with Session(engine) as session:
                    print(reference, "->", reconcile_reference(session, reference))
            else:
                transaction = fetch_transaction(reference)
                print(reference, "-> Paystack:", (transaction or {}).get("status", "not found"))
        except AppError as exc:
            print(reference, "-> error:", exc.message)

    if not apply:
        print("Dry run only. Pass --apply to complete the successful ones.")


if __name__ == "__main__":
    main()

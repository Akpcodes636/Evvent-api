"""
Make an existing admin a super admin.

Usage (from the repository root):
    python -m scripts.make_super_admin admin@example.com
"""
import sys

from sqlmodel import Session, select

from database.session import engine
from model.user import AccountType, User


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit(__doc__)

    with Session(engine) as session:
        user = session.exec(select(User).where(User.email == sys.argv[1].lower())).first()
        if not user or user.account_type != AccountType.admin:
            sys.exit("No admin account found with that email")
        user.is_super_admin = True
        session.add(user)
        session.commit()

    print("Done: this admin is now a super admin")


if __name__ == "__main__":
    main()

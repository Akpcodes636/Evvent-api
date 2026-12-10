from sqlmodel import SQLModel

from database.session import engine
from model.booking import AttendeeDetail, Order, Payment, Payout
from model.contact import ContactMessage
from model.staff import EventStaff, EventStaffInvite
from model.event import Category, Event, EventCategoryLink, EventImage, TicketType, UserCategoryPreference
from model.user import PasswordResetToken, RefreshToken, User


def init_db():
    SQLModel.metadata.create_all(engine)

"""Все модели импортируются здесь, чтобы Base.metadata была полной.

Alembic и create_all видят только то, что импортировано.
"""

from app.db.base import Base
from app.db.models.bookings import Booking
from app.db.models.clients import Client, MasterClient
from app.db.models.loyalty import (
    LoyaltySettings,
    PointsLedger,
    PointsLot,
    Redemption,
    Referral,
    Reward,
)
from app.db.models.masters import Master, Service, TimeOff, WorkingHours
from app.db.models.money import DayClosure, Expense, Payment, SalesPlan
from app.db.models.ops import Event, Outbox, Photo, WaitlistEntry
from app.db.models.reviews import Review

__all__ = [
    "Base",
    "Booking",
    "Client",
    "DayClosure",
    "Event",
    "Expense",
    "LoyaltySettings",
    "Master",
    "MasterClient",
    "Outbox",
    "Payment",
    "Photo",
    "PointsLedger",
    "PointsLot",
    "Redemption",
    "Review",
    "Referral",
    "Reward",
    "SalesPlan",
    "Service",
    "TimeOff",
    "WaitlistEntry",
    "WorkingHours",
]

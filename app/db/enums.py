import enum


class BookingStatus(enum.StrEnum):
    pending = "pending"
    confirmed = "confirmed"
    completed = "completed"
    cancelled_by_client = "cancelled_by_client"
    cancelled_by_master = "cancelled_by_master"
    no_show = "no_show"


#: Статусы, которые занимают время в расписании и участвуют в защите от двойной брони.
BLOCKING_STATUSES: tuple[BookingStatus, ...] = (
    BookingStatus.pending,
    BookingStatus.confirmed,
    BookingStatus.completed,
)


class BookingSource(enum.StrEnum):
    """Откуда пришла запись. Питает отчёт «Бот заработал»."""

    direct = "direct"
    master = "master"
    waitlist = "waitlist"
    reactivation = "reactivation"
    referral = "referral"
    flash = "flash"


class PaymentKind(enum.StrEnum):
    payment = "payment"
    prepayment = "prepayment"
    refund = "refund"
    forfeit = "forfeit"  # удержанная предоплата при неявке
    correction = "correction"  # сторно ошибочной строки


class PaymentMethod(enum.StrEnum):
    cash = "cash"
    transfer = "transfer"
    card = "card"
    certificate = "certificate"


class LoyaltyTier(enum.StrEnum):
    newbie = "newbie"
    regular = "regular"
    vip = "vip"
    dormant = "dormant"


class WaitlistStatus(enum.StrEnum):
    active = "active"
    offered = "offered"
    converted = "converted"
    expired = "expired"


class OutboxStatus(enum.StrEnum):
    scheduled = "scheduled"
    sending = "sending"
    sent = "sent"
    failed = "failed"
    cancelled = "cancelled"


class ReferralStatus(enum.StrEnum):
    pending = "pending"
    rewarded = "rewarded"
    rejected = "rejected"


class Actor(enum.StrEnum):
    client = "client"
    master = "master"
    system = "system"

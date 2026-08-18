import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    Date,
    Enum,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, PkMixin
from app.db.enums import Actor, PaymentKind, PaymentMethod


class Payment(Base, CreatedAtMixin):
    """Факт движения денег. Только вставка.

    Сумма никогда не редактируется: ошибка исправляется строкой kind='correction'
    со ссылкой в reverses_id. Иначе через полгода невозможно объяснить, откуда
    взялась выручка за март, и мастер перестаёт доверять цифрам.
    """

    __tablename__ = "payments"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("direction IN (-1, 1)", name="direction_valid"),
        Index("ix_payments_master_date", "master_id", "business_date"),
        Index("ix_payments_booking", "booking_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="SET NULL")
    )
    #: Пусто у продажи без записи: сертификат, товар, доплата.
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    reverses_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("payments.id", ondelete="RESTRICT")
    )

    kind: Mapped[PaymentKind] = mapped_column(
        Enum(PaymentKind, name="payment_kind", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    method: Mapped[PaymentMethod] = mapped_column(
        Enum(PaymentMethod, name="payment_method", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    amount: Mapped[Decimal] = mapped_column(nullable=False)
    #: +1 приход, −1 возврат или сторно. Выручка = SUM(amount * direction).
    direction: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=1)

    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    paid_at: Mapped[datetime] = mapped_column(nullable=False)

    created_by: Mapped[Actor] = mapped_column(
        Enum(Actor, name="actor", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=Actor.master,
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(120), unique=True)
    note: Mapped[str | None] = mapped_column(Text)
    external_id: Mapped[str | None] = mapped_column(String(120))


class SalesPlan(Base, PkMixin, CreatedAtMixin):
    """План выручки на месяц. period_start — всегда первое число."""

    __tablename__ = "sales_plans"
    __table_args__ = (
        CheckConstraint("revenue_target >= 0", name="target_non_negative"),
        CheckConstraint("EXTRACT(DAY FROM period_start) = 1", name="period_starts_on_first"),
        Index("uq_sales_plans_master_period", "master_id", "period_start", unique=True),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    revenue_target: Mapped[Decimal] = mapped_column(nullable=False)
    bookings_target: Mapped[int | None] = mapped_column(Integer)
    #: 'manual' — поставил мастер, 'auto' — подставили расчётом.
    origin: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")


class DayClosure(Base):
    """Итог рабочего дня. Пишется вечерним закрытием — 4 нажатия мастера."""

    __tablename__ = "day_closures"
    #: cash_diff вычисляет база — забираем сразу, см. Booking.
    __mapper_args__ = {"eager_defaults": True}

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), primary_key=True
    )
    business_date: Mapped[date] = mapped_column(Date, primary_key=True)

    revenue_total: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    cash_expected: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    #: Сколько мастер реально насчитала в кошельке. Пусто — сверку не делали.
    cash_counted: Mapped[Decimal | None]
    cash_diff: Mapped[Decimal | None] = mapped_column(
        Computed("cash_counted - cash_expected", persisted=True)
    )

    visits_done: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no_shows: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    closed_at: Mapped[datetime] = mapped_column(nullable=False)


class Expense(Base, PkMixin, CreatedAtMixin):
    """Расход одной строкой — даёт строку «чистыми» в отчёте месяца."""

    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        Index("ix_expenses_master_date", "master_id", "business_date"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[Decimal] = mapped_column(nullable=False)
    business_date: Mapped[date] = mapped_column(Date, nullable=False)
    note: Mapped[str | None] = mapped_column(Text)

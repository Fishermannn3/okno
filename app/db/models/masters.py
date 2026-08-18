from datetime import datetime, time
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, CreatedAtMixin, PkMixin


class Master(Base, PkMixin, CreatedAtMixin):
    """Мастер — владелец рабочего места и единственный администратор своих данных."""

    __tablename__ = "masters"

    tg_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)

    name: Mapped[str] = mapped_column(String(120), nullable=False)
    city: Mapped[str | None] = mapped_column(String(120))
    tz: Mapped[str] = mapped_column(String(64), nullable=False, default="Europe/Moscow")
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(255))
    directions: Mapped[str | None] = mapped_column(Text)
    niche: Mapped[str | None] = mapped_column(String(32))
    #: Рассказ о себе: какими материалами работает, какие бренды,
    #: чем отличается. Клиент видит это на витрине.
    about: Mapped[str | None] = mapped_column(Text)

    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Подписка действует до этой даты. Пусто — не работает вовсе.
    plan_until: Mapped[datetime | None]
    #: Пробный период или уже оплачено. Снимается первым продлением.
    is_trial: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    services: Mapped[list["Service"]] = relationship(back_populates="master", lazy="raise")
    working_hours: Mapped[list["WorkingHours"]] = relationship(
        back_populates="master", lazy="raise"
    )


class Service(Base, PkMixin):
    """Услуга. duration_min — время работы, buffer_min — уборка после клиента."""

    __tablename__ = "services"
    __table_args__ = (
        CheckConstraint("duration_min > 0", name="duration_positive"),
        CheckConstraint("buffer_min >= 0", name="buffer_non_negative"),
        CheckConstraint("price >= 0", name="price_non_negative"),
        Index("ix_services_master_active", "master_id", "is_active"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    #: Что входит, каким материалом работает, любые тонкости.
    #: Клиент видит это на экране подтверждения.
    description: Mapped[str | None] = mapped_column(Text)
    price: Mapped[Decimal] = mapped_column(nullable=False)
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_min: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Через сколько дней клиента зовут снова. Основа реактивации.
    cycle_days: Mapped[int | None] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    master: Mapped[Master] = relationship(back_populates="services", lazy="raise")

    @property
    def total_min(self) -> int:
        """Сколько времени услуга занимает в расписании."""
        return self.duration_min + self.buffer_min


class WorkingHours(Base, PkMixin):
    """Рабочие часы по дню недели. До двух интервалов в день — обед посередине."""

    __tablename__ = "working_hours"
    __table_args__ = (
        UniqueConstraint("master_id", "weekday", "start_time"),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="weekday_range"),
        CheckConstraint("end_time > start_time", name="interval_positive"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    #: 0 — понедельник, 6 — воскресенье.
    weekday: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    start_time: Mapped[time] = mapped_column(Time, nullable=False)
    end_time: Mapped[time] = mapped_column(Time, nullable=False)

    master: Mapped[Master] = relationship(back_populates="working_hours", lazy="raise")


class TimeOff(Base, PkMixin):
    """Выходной, отпуск или окно, закрытое вручную."""

    __tablename__ = "time_off"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="interval_positive"),
        Index("ix_time_off_master_range", "master_id", "starts_at", "ends_at"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(nullable=False)
    ends_at: Mapped[datetime] = mapped_column(nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255))

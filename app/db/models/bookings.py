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
    String,
    Text,
    Uuid,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin
from app.db.enums import Actor, BookingSource, BookingStatus

#: Статусы, занимающие время в расписании. Дублируется в SQL ограничения ниже —
#: менять только вместе с BLOCKING_STATUSES и новой миграцией.
_BLOCKING_SQL = "status IN ('pending','confirmed','completed')"


class Booking(Base, CreatedAtMixin):
    """Запись клиента.

    Двойную бронь ловит ограничение bookings_no_overlap на уровне базы: проверка
    занятости в коде не спасает от двух клиенток, нажавших на один слот в одну секунду.
    """

    __tablename__ = "bookings"
    #: total_due считает база. Без eager_defaults обращение к нему после
    #: вставки уходит в ленивую подгрузку и падает в асинхронном режиме.
    __mapper_args__ = {"eager_defaults": True}
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="interval_positive"),
        CheckConstraint("duration_min > 0", name="duration_positive"),
        CheckConstraint("buffer_min >= 0", name="buffer_non_negative"),
        CheckConstraint(
            "price_amount >= discount_amount + points_amount", name="discounts_within_price"
        ),
        CheckConstraint(
            "discount_amount >= 0 AND points_amount >= 0", name="deductions_non_negative"
        ),
        ExcludeConstraint(
            ("master_id", "="),
            (literal_column("tstzrange(starts_at, ends_at)"), "&&"),
            using="gist",
            where=text(_BLOCKING_SQL),
            name="bookings_no_overlap",
        ),
        Index("ix_bookings_master_starts", "master_id", "starts_at"),
        Index("ix_bookings_master_date", "master_id", "business_date"),
        Index("ix_bookings_client_starts", "client_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="RESTRICT"), nullable=False
    )
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id", ondelete="RESTRICT"), nullable=False
    )

    starts_at: Mapped[datetime] = mapped_column(nullable=False)
    #: Конец включая буфер — именно он занимает место в расписании.
    ends_at: Mapped[datetime] = mapped_column(nullable=False)
    #: Сколько идёт сама работа и сколько нужно на уборку после. Снимок с
    #: услуги в момент записи: мастер правит их при подтверждении, потому что
    #: одной клиентке нужен час, а другой три, и знает это только она.
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_min: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Календарная дата в часовом поясе мастера. Считать от UTC нельзя:
    #: вечерние записи уедут в соседний день и сломают выручку.
    business_date: Mapped[date] = mapped_column(Date, nullable=False)

    status: Mapped[BookingStatus] = mapped_column(
        Enum(BookingStatus, name="booking_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=BookingStatus.pending,
    )
    source: Mapped[BookingSource] = mapped_column(
        Enum(BookingSource, name="booking_source", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=BookingSource.direct,
    )

    #: Снимок цены на момент записи, а не ссылка на прайс: цены меняются.
    price_amount: Mapped[Decimal] = mapped_column(nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    #: Баллы уменьшают начисление, но платежом не являются.
    points_amount: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    total_due: Mapped[Decimal] = mapped_column(
        Computed("price_amount - discount_amount - points_amount", persisted=True),
        nullable=False,
    )

    confirmed_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None] = mapped_column(Text)

    idempotency_key: Mapped[str | None] = mapped_column(String(120), unique=True)
    created_by: Mapped[Actor] = mapped_column(
        Enum(Actor, name="actor", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=Actor.client,
    )

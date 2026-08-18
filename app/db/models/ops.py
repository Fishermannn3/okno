import uuid
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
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
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, PkMixin
from app.db.enums import OutboxStatus, WaitlistStatus


class WaitlistEntry(Base, PkMixin, CreatedAtMixin):
    """Заявка на занятое время. Не удаляется, когда клиент проиграл гонку за слот."""

    __tablename__ = "waitlist_entries"
    __table_args__ = (
        CheckConstraint("date_to >= date_from", name="range_valid"),
        Index("ix_waitlist_master_active", "master_id", "status", "date_from"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    service_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("services.id", ondelete="CASCADE"), nullable=False
    )

    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)
    #: Предпочтительные часы, включительно. Пусто — согласна на любое время.
    pref_hour_from: Mapped[int | None] = mapped_column(SmallInteger)
    pref_hour_to: Mapped[int | None] = mapped_column(SmallInteger)

    status: Mapped[WaitlistStatus] = mapped_column(
        Enum(
            WaitlistStatus,
            name="waitlist_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        default=WaitlistStatus.active,
    )
    offered_slot_start: Mapped[datetime | None]
    offer_expires_at: Mapped[datetime | None]
    converted_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )


class Outbox(Base, PkMixin, CreatedAtMixin):
    """Единая очередь всех исходящих сообщений.

    Прямые вызовы Telegram API из бизнес-логики запрещены: только через outbox.
    Уникальный dedup_key — единственное, что спасает от двойного напоминания
    после перезапуска планировщика, а двойное напоминание в 7 утра стоит клиента.
    """

    __tablename__ = "outbox"
    __table_args__ = (
        Index("ix_outbox_due", "status", "scheduled_at"),
        Index("ix_outbox_master", "master_id"),
    )

    master_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE")
    )
    client_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE")
    )
    #: Кому шлём: chat_id в Telegram.
    chat_id: Mapped[int] = mapped_column(BigInteger, nullable=False)

    kind: Mapped[str] = mapped_column(String(48), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    #: Маркетинговые режутся лимитом частоты, транзакционные — никогда.
    is_marketing: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    dedup_key: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    scheduled_at: Mapped[datetime] = mapped_column(nullable=False)
    sent_at: Mapped[datetime | None]
    status: Mapped[OutboxStatus] = mapped_column(
        Enum(OutboxStatus, name="outbox_status", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=OutboxStatus.scheduled,
    )
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(Text)


class Event(Base, PkMixin, CreatedAtMixin):
    """Событие аналитики. Пишется синхронно с действием."""

    __tablename__ = "events"
    __table_args__ = (Index("ix_events_name_created", "name", "created_at"),)

    master_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE")
    )
    client_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    props: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)


class Photo(Base, PkMixin, CreatedAtMixin):
    """Фото мастера: место работы, дорога, готовые работы.

    Храним идентификатор файла в Telegram, а не сам файл: Telegram отдаёт
    его сам, отдельное хранилище не нужно. Фото клиента — только с её
    явного согласия.
    """

    __tablename__ = "photos"
    __table_args__ = (
        Index("ix_photos_master_client", "master_id", "client_id"),
        Index("ix_photos_master_kind", "master_id", "kind", "sort_order"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="SET NULL")
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    #: Идентификатор файла в Telegram — по нему фото пересылается клиенту.
    tg_file_id: Mapped[str | None] = mapped_column(Text)
    #: place — место работы, directions — дорога, work — готовая работа.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="work")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Осталось от плана хранить файлы у себя. Пока не используется.
    s3_key: Mapped[str | None] = mapped_column(String(255))
    taken_at: Mapped[datetime | None]
    #: Разрешено ли показывать в подборке для соцсетей.
    is_public: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

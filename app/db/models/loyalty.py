import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, PkMixin
from app.db.enums import ReferralStatus


class LoyaltySettings(Base, PkMixin):
    """Настройки программы. Мастер вправе выкрутить или выключить её целиком."""

    __tablename__ = "loyalty_settings"

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), unique=True, nullable=False
    )
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    #: Доля чека, начисляемая баллами за состоявшийся визит.
    earn_rate: Mapped[Decimal] = mapped_column(nullable=False, default=Decimal("0.05"))
    #: Сколько рублей стоит один балл при списании.
    ruble_per_point: Mapped[Decimal] = mapped_column(nullable=False, default=Decimal("1.00"))
    #: Потолок оплаты баллами: не больше 30% чека, иначе клиент перестаёт платить деньгами.
    max_pay_pct: Mapped[Decimal] = mapped_column(nullable=False, default=Decimal("0.30"))
    expire_days: Mapped[int] = mapped_column(Integer, nullable=False, default=180)


class PointsLot(Base, PkMixin):
    """Партия начисленных баллов со своим сроком сгорания.

    Списание идёт FIFO по expires_at. Баланс — это SUM(remaining) по живым партиям;
    отдельного поля с балансом не существует и существовать не должно.
    """

    __tablename__ = "points_lots"
    __table_args__ = (
        CheckConstraint("amount > 0", name="amount_positive"),
        CheckConstraint("remaining >= 0 AND remaining <= amount", name="remaining_within_amount"),
        # Частичный индекс: живые партии — единственное, по чему ходит списание.
        Index(
            "ix_points_lots_live",
            "master_id",
            "client_id",
            "expires_at",
            postgresql_where=text("remaining > 0"),
        ),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    remaining: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(48), nullable=False)
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    earned_at: Mapped[datetime] = mapped_column(nullable=False)
    expires_at: Mapped[datetime | None]


class PointsLedger(Base, PkMixin, CreatedAtMixin):
    """Неизменяемый журнал. Только вставка.

    Иначе через полгода не объяснить клиентке, откуда у неё минус 300.
    """

    __tablename__ = "points_ledger"
    __table_args__ = (
        Index("ix_points_ledger_master_client", "master_id", "client_id", "id"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    #: + начисление, − списание, штраф или сгорание.
    delta: Mapped[int] = mapped_column(Integer, nullable=False)
    reason: Mapped[str] = mapped_column(String(48), nullable=False)
    lot_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("points_lots.id", ondelete="SET NULL")
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    redemption_id: Mapped[int | None] = mapped_column(BigInteger)


class Reward(Base, PkMixin):
    """Витрина наград. cost_to_master — для отчёта, клиенту не показывается."""

    __tablename__ = "rewards"
    __table_args__ = (
        CheckConstraint("cost_points > 0", name="cost_positive"),
        Index("ix_rewards_master_active", "master_id", "is_active"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    cost_points: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_to_master: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Redemption(Base, PkMixin, CreatedAtMixin):
    __tablename__ = "redemptions"

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    reward_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("rewards.id", ondelete="RESTRICT"), nullable=False
    )
    booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    points_spent: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="reserved")


class Referral(Base, PkMixin, CreatedAtMixin):
    """Приглашение. Баллы обеим сторонам только после состоявшегося визита подруги."""

    __tablename__ = "referrals"
    __table_args__ = (
        UniqueConstraint("master_id", "invited_client_id"),
        CheckConstraint("inviter_client_id <> invited_client_id", name="no_self_invite"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    inviter_client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    invited_client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )
    status: Mapped[ReferralStatus] = mapped_column(
        Enum(
            ReferralStatus,
            name="referral_status",
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        default=ReferralStatus.pending,
    )
    qualifying_booking_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("bookings.id", ondelete="SET NULL")
    )
    rewarded_at: Mapped[datetime | None]
    reject_reason: Mapped[str | None] = mapped_column(Text)

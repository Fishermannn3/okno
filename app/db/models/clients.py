from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    Enum,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, CreatedAtMixin, PkMixin
from app.db.enums import LoyaltyTier


class Client(Base, PkMixin, CreatedAtMixin):
    """Клиент — глобальная сущность: один бот на всех мастеров, один аккаунт на клиента.

    tg_user_id пуст у «призрака» — клиента, которого мастер завёл руками.
    Привязка к Telegram происходит при первом входе по совпадению телефона.
    """

    __tablename__ = "clients"
    __table_args__ = (Index("ix_clients_phone", "phone"),)

    tg_user_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    phone: Mapped[str | None] = mapped_column(String(20))
    #: Ник в Telegram без собачки. Меняется по воле человека, поэтому
    #: обновляется при каждом заходе и никогда не служит ключом.
    username: Mapped[str | None] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    birthday: Mapped[date | None] = mapped_column(Date)

    #: Бот заблокирован клиентом — исключаем из рассылок, мастеру показываем пометку.
    is_bot_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    #: Согласие на обработку персональных данных, 152-ФЗ.
    consent_at: Mapped[datetime | None]


class MasterClient(Base, PkMixin, CreatedAtMixin):
    """Отношения конкретного клиента с конкретным мастером.

    Здесь живут баллы, статус, история и заметки — то, ради чего мастер не уходит
    к бесплатному аналогу.
    """

    __tablename__ = "master_clients"
    __table_args__ = (
        UniqueConstraint("master_id", "client_id"),
        UniqueConstraint("master_id", "ref_code"),
        Index("ix_master_clients_master_last_visit", "master_id", "last_visit_at"),
    )

    master_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("masters.id", ondelete="CASCADE"), nullable=False
    )
    client_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False
    )

    tier: Mapped[LoyaltyTier] = mapped_column(
        Enum(LoyaltyTier, name="loyalty_tier", values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        default=LoyaltyTier.newbie,
    )

    first_visit_at: Mapped[datetime | None]
    last_visit_at: Mapped[datetime | None]
    visits_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    no_show_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    lifetime_revenue: Mapped[Decimal] = mapped_column(nullable=False, default=0)
    #: Фактический цикл этого клиента, а не справочный цикл услуги.
    avg_cycle_days: Mapped[int | None] = mapped_column(Integer)

    notes: Mapped[str | None] = mapped_column(Text)
    color_formula: Mapped[str | None] = mapped_column(Text)
    allergies: Mapped[str | None] = mapped_column(Text)

    marketing_opt_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    #: Личный код клиента для реферальной ссылки ?start=r_<slug>_<ref_code>.
    ref_code: Mapped[str | None] = mapped_column(String(12))
    invited_by_client_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("clients.id", ondelete="SET NULL")
    )

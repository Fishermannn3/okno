"""Деньги: закрытие дня, оплаты, план-факт.

Начисление и оплата — разные вещи. У записи есть сумма к оплате, у мастера —
полученные платежи. Их разница и есть контроль.

Журнал оплат неизменяемый: сумма никогда не редактируется, ошибка
исправляется сторнирующей строкой. Иначе через полгода невозможно объяснить,
откуда взялась выручка за март, и мастер перестаёт доверять цифрам.
"""

import calendar
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import Actor, BookingStatus, PaymentKind, PaymentMethod
from app.db.models import Booking, DayClosure, Master, Payment, SalesPlan, WorkingHours
from app.db.repo import bookings_of_day
from app.services import clients as client_stats

#: Записи с коротким плечом — только они дают темп, иначе двойной счёт
#: с уже забронированной частью месяца.
SHORT_LEAD_DAYS = 7
PLAN_ROUNDING = 5_000
PLAN_LOAD_FACTOR = Decimal("0.75")
#: Больше этого за день мастер физически не примет. Нужно, чтобы не
#: показывать «заполните 76 окон за 11 дней» — такая подсказка врёт.
MAX_SLOTS_PER_DAY = 5


def month_bounds(day: date) -> tuple[date, date]:
    first = day.replace(day=1)
    last = day.replace(day=calendar.monthrange(day.year, day.month)[1])
    return first, last


# ---------------------------------------------------------------- оплаты


async def record_payment(
    session: AsyncSession,
    *,
    master: Master,
    booking: Booking | None,
    amount: Decimal,
    method: PaymentMethod,
    kind: PaymentKind = PaymentKind.payment,
    business_date: date | None = None,
    note: str | None = None,
    now: datetime | None = None,
) -> Payment:
    now = now or datetime.now(UTC)
    tz = ZoneInfo(master.tz)
    payment = Payment(
        id=uuid.uuid4(),
        master_id=master.id,
        client_id=booking.client_id if booking else None,
        booking_id=booking.id if booking else None,
        kind=kind,
        method=method,
        amount=amount,
        direction=-1 if kind is PaymentKind.refund else 1,
        business_date=business_date or now.astimezone(tz).date(),
        paid_at=now,
        created_by=Actor.master,
        note=note,
    )
    session.add(payment)
    await session.flush()
    return payment


async def paid_for_booking(session: AsyncSession, booking_id: uuid.UUID) -> Decimal:
    total = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount * Payment.direction), 0)).where(
            Payment.booking_id == booking_id
        )
    )
    return Decimal(total or 0)


# ---------------------------------------------------------------- закрытие дня


@dataclass(frozen=True, slots=True)
class ClosureResult:
    revenue: Decimal
    visits: int
    no_shows: int
    unpaid: Decimal


async def close_day(
    session: AsyncSession,
    *,
    master: Master,
    business_date: date,
    attended: set[uuid.UUID],
    method: PaymentMethod | None,
    now: datetime | None = None,
) -> ClosureResult:
    """Отмечает явки, заводит оплаты и записывает итог дня.

    Неявка ставится только рукой мастера. Автоматически — никогда: молчание
    мастера не означает, что клиентка не пришла.
    """
    now = now or datetime.now(UTC)
    bookings = await bookings_of_day(session, master.id, business_date)

    revenue = Decimal(0)
    unpaid = Decimal(0)
    visits = 0
    no_shows = 0

    for booking in bookings:
        if booking.id in attended:
            booking.status = BookingStatus.completed
            visits += 1
            await client_stats.register_visit(
                session, master_id=master.id, booking=booking, now=now
            )
            if method is not None:
                await record_payment(
                    session,
                    master=master,
                    booking=booking,
                    amount=Decimal(booking.total_due),
                    method=method,
                    business_date=business_date,
                    now=now,
                )
                revenue += Decimal(booking.total_due)
            else:
                unpaid += Decimal(booking.total_due)
        else:
            booking.status = BookingStatus.no_show
            no_shows += 1
            await client_stats.register_no_show(
                session, master_id=master.id, client_id=booking.client_id
            )

    closure = await session.get(DayClosure, (master.id, business_date))
    if closure is None:
        closure = DayClosure(master_id=master.id, business_date=business_date)
        session.add(closure)

    closure.revenue_total = revenue
    closure.cash_expected = revenue if method is PaymentMethod.cash else Decimal(0)
    closure.visits_done = visits
    closure.no_shows = no_shows
    closure.closed_at = now

    await session.flush()
    return ClosureResult(revenue=revenue, visits=visits, no_shows=no_shows, unpaid=unpaid)


# ---------------------------------------------------------------- план-факт


@dataclass(frozen=True, slots=True)
class PlanFact:
    target: Decimal
    fact: Decimal
    booked: Decimal
    forecast: Decimal
    gap: Decimal
    slots_needed: int
    days_passed: int
    days_left: int
    avg_check: Decimal
    unpaid: Decimal

    @property
    def reachable(self) -> bool:
        """Влезает ли разрыв в оставшуюся вместимость расписания.

        Без истории средний чек неизвестен, и судить не из чего — тогда
        не пугаем мастера, а молчим.
        """
        if self.gap <= 0 or self.avg_check <= 0:
            return True
        capacity = Decimal(self.days_left * MAX_SLOTS_PER_DAY) * self.avg_check
        return self.gap <= capacity

    @property
    def status(self) -> str:
        if self.target <= 0:
            return "none"
        if self.forecast >= self.target * Decimal("1.05"):
            return "ahead"
        if self.forecast >= self.target * Decimal("0.90"):
            return "on_track"
        return "behind"

    @property
    def done_pct(self) -> int:
        if self.target <= 0:
            return 0
        return min(100, int(self.fact / self.target * 100))


async def _working_days(
    session: AsyncSession, master_id: int, first: date, last: date
) -> list[date]:
    weekdays = set(
        await session.scalars(
            select(WorkingHours.weekday).where(WorkingHours.master_id == master_id)
        )
    )
    days: list[date] = []
    cursor = first
    while cursor <= last:
        if cursor.weekday() in weekdays:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


async def plan_fact(
    session: AsyncSession, master: Master, *, today: date | None = None
) -> PlanFact:
    tz = ZoneInfo(master.tz)
    now = datetime.now(UTC)
    today = today or now.astimezone(tz).date()
    first, last = month_bounds(today)

    plan = await session.scalar(
        select(SalesPlan).where(
            SalesPlan.master_id == master.id, SalesPlan.period_start == first
        )
    )
    target = Decimal(plan.revenue_target) if plan else Decimal(0)

    fact = Decimal(
        await session.scalar(
            select(func.coalesce(func.sum(Payment.amount * Payment.direction), 0)).where(
                Payment.master_id == master.id,
                Payment.business_date.between(first, last),
            )
        )
        or 0
    )

    # Законтрактовано: будущие записи месяца за вычетом уже полученного по ним.
    booked = Decimal(
        await session.scalar(
            select(func.coalesce(func.sum(Booking.total_due), 0)).where(
                Booking.master_id == master.id,
                Booking.business_date.between(first, last),
                Booking.starts_at > now,
                Booking.status.in_((BookingStatus.pending, BookingStatus.confirmed)),
            )
        )
        or 0
    )

    unpaid = Decimal(
        await session.scalar(
            select(func.coalesce(func.sum(Booking.total_due), 0)).where(
                Booking.master_id == master.id,
                Booking.business_date.between(first, last),
                Booking.status == BookingStatus.completed,
                ~Booking.id.in_(select(Payment.booking_id).where(Payment.booking_id.isnot(None))),
            )
        )
        or 0
    )

    working = await _working_days(session, master.id, first, last)
    days_passed = len([d for d in working if d <= today])
    days_left = len([d for d in working if d > today])

    # Темп — только по «коротким» записям, иначе двойной счёт с booked.
    short_revenue = Decimal(
        await session.scalar(
            select(func.coalesce(func.sum(Booking.total_due), 0)).where(
                Booking.master_id == master.id,
                Booking.business_date.between(first, last),
                Booking.status == BookingStatus.completed,
                Booking.starts_at - Booking.created_at
                <= timedelta(days=SHORT_LEAD_DAYS),
            )
        )
        or 0
    )
    velocity = short_revenue / max(days_passed, 1)

    forecast = fact + booked + velocity * days_left
    gap = max(Decimal(0), target - forecast)

    avg_check = Decimal(
        await session.scalar(
            select(func.coalesce(func.avg(Booking.total_due), 0)).where(
                Booking.master_id == master.id,
                Booking.status == BookingStatus.completed,
            )
        )
        or 0
    )
    slots_needed = math.ceil(gap / avg_check) if gap > 0 and avg_check > 0 else 0

    return PlanFact(
        target=target,
        fact=fact,
        booked=booked,
        forecast=forecast,
        gap=gap,
        slots_needed=slots_needed,
        days_passed=days_passed,
        days_left=days_left,
        avg_check=avg_check,
        unpaid=unpaid,
    )


async def suggest_plan(session: AsyncSession, master: Master, today: date) -> Decimal:
    """Подсказка, а не навязанная цифра: рабочие дни × окна × чек × загрузка."""
    first, last = month_bounds(today)
    working = await _working_days(session, master.id, first, last)

    avg_check = Decimal(
        await session.scalar(
            select(func.coalesce(func.avg(Booking.total_due), 0)).where(
                Booking.master_id == master.id,
                Booking.status == BookingStatus.completed,
            )
        )
        or 0
    )
    if avg_check <= 0:
        avg_check = Decimal(
            await session.scalar(
                select(func.coalesce(func.avg(Booking.price_amount), 0)).where(
                    Booking.master_id == master.id
                )
            )
            or 2000
        )

    slots_per_day = 4
    raw = len(working) * slots_per_day * avg_check * PLAN_LOAD_FACTOR
    rounded = int(raw / PLAN_ROUNDING) * PLAN_ROUNDING
    return Decimal(max(rounded, PLAN_ROUNDING))


async def set_plan(
    session: AsyncSession, master: Master, period_start: date, target: Decimal
) -> SalesPlan:
    plan = await session.scalar(
        select(SalesPlan).where(
            SalesPlan.master_id == master.id, SalesPlan.period_start == period_start
        )
    )
    if plan is None:
        plan = SalesPlan(
            master_id=master.id, period_start=period_start, revenue_target=target
        )
        session.add(plan)
    else:
        plan.revenue_target = target
    await session.flush()
    return plan


async def revenue_by_source(
    session: AsyncSession, master: Master, first: date, last: date
) -> list[tuple[str, int, Decimal]]:
    """Отчёт «Бот заработал»: выручка в разрезе источника записи."""
    rows = await session.execute(
        select(
            Booking.source,
            func.count(Booking.id),
            func.coalesce(func.sum(Booking.total_due), 0),
        )
        .where(
            Booking.master_id == master.id,
            Booking.business_date.between(first, last),
            Booking.status == BookingStatus.completed,
        )
        .group_by(Booking.source)
        .order_by(func.sum(Booking.total_due).desc())
    )
    return [(source, count, Decimal(total)) for source, count, total in rows]


@dataclass(frozen=True, slots=True)
class PeriodSummary:
    """Итог за произвольный отрезок. Всё считается от факта, не от плана."""

    first: date
    last: date
    visits: int
    revenue: Decimal
    paid: Decimal
    no_shows: int
    cancelled: int
    days_closed: int
    by_source: list[tuple[str, int, Decimal]]

    @property
    def unpaid(self) -> Decimal:
        return self.revenue - self.paid

    @property
    def average(self) -> Decimal:
        return (self.revenue / self.visits).quantize(Decimal("1")) if self.visits else Decimal(0)

    @property
    def per_day(self) -> Decimal:
        span = (self.last - self.first).days + 1
        return (self.revenue / span).quantize(Decimal("1")) if span else Decimal(0)


async def period_summary(
    session: AsyncSession, master: Master, first: date, last: date
) -> PeriodSummary:
    """Сколько заработано, сколько не дошло и сколько ещё не заплачено."""
    counts = await session.execute(
        select(
            Booking.status,
            func.count(Booking.id),
            func.coalesce(func.sum(Booking.total_due), 0),
        )
        .where(
            Booking.master_id == master.id,
            Booking.business_date.between(first, last),
        )
        .group_by(Booking.status)
    )
    visits = no_shows = cancelled = 0
    revenue = Decimal(0)
    for status, count, total in counts:
        if status is BookingStatus.completed:
            visits, revenue = count, Decimal(total)
        elif status is BookingStatus.no_show:
            no_shows = count
        elif status in (
            BookingStatus.cancelled_by_client,
            BookingStatus.cancelled_by_master,
        ):
            cancelled += count

    paid = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(
            Payment.master_id == master.id,
            Payment.business_date.between(first, last),
        )
    )
    days_closed = await session.scalar(
        select(func.count(DayClosure.business_date)).where(
            DayClosure.master_id == master.id,
            DayClosure.business_date.between(first, last),
        )
    )

    return PeriodSummary(
        first=first,
        last=last,
        visits=visits,
        revenue=revenue,
        paid=Decimal(paid or 0),
        no_shows=no_shows,
        cancelled=cancelled,
        days_closed=days_closed or 0,
        by_source=await revenue_by_source(session, master, first, last),
    )

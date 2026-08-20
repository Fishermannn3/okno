"""Длительность и уборка живут в записи, а не только в услуге.

Прайс говорит, сколько идёт маникюр вообще. Но одной клиентке нужен час,
другой три, и знает это мастер — в тот момент, когда подтверждает запись.
Снимок обоих чисел в записи заодно делает историю честной: услуга может
подорожать и удлиниться, а прошлая запись должна помнить своё.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0006_booking_duration"
down_revision: str | None = "0005_showcase"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("bookings", sa.Column("duration_min", sa.Integer(), nullable=True))
    op.add_column("bookings", sa.Column("buffer_min", sa.Integer(), nullable=True))

    # Старые записи берут числа из своей услуги: ends_at у них уже посчитан
    # по ним же, так что расписание не сдвинется ни на минуту.
    op.execute(
        """
        UPDATE bookings b
           SET duration_min = s.duration_min,
               buffer_min = s.buffer_min
          FROM services s
         WHERE s.id = b.service_id
        """
    )
    # Услугу могли удалить — тогда считаем от самого интервала.
    op.execute(
        """
        UPDATE bookings
           SET duration_min = GREATEST(
                   1, (EXTRACT(EPOCH FROM (ends_at - starts_at)) / 60)::int
               ),
               buffer_min = 0
         WHERE duration_min IS NULL
        """
    )

    op.alter_column("bookings", "duration_min", nullable=False)
    op.alter_column("bookings", "buffer_min", nullable=False)
    op.create_check_constraint("duration_positive", "bookings", "duration_min > 0")
    op.create_check_constraint("buffer_non_negative", "bookings", "buffer_min >= 0")


def downgrade() -> None:
    op.drop_constraint("buffer_non_negative", "bookings", type_="check")
    op.drop_constraint("duration_positive", "bookings", type_="check")
    op.drop_column("bookings", "buffer_min")
    op.drop_column("bookings", "duration_min")

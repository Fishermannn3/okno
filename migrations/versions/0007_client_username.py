"""Ник клиента в Telegram — чтобы мастер могла открыть профиль одним нажатием.

Записалась «Катя», а кто это из трёх Кать — мастер вспоминает по переписке.
Ссылка на профиль убирает этот шаг.
"""

import sqlalchemy as sa
from alembic import op

revision: str = "0007_client_username"
down_revision: str | None = "0006_booking_duration"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("clients", sa.Column("username", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("clients", "username")

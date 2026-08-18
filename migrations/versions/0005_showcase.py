"""Витрина мастера: фото места, дороги и работ, рассказ о материалах.

Фото храним идентификатором Telegram, а не файлом: их отдаёт сам Telegram,
хранилище не нужно и место не расходуется.

Revision ID: 0005_showcase
Revises: 0004_service_details
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005_showcase"
down_revision: str | None = "0004_service_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE photos ALTER COLUMN s3_key DROP NOT NULL")
    op.execute("ALTER TABLE photos ADD COLUMN tg_file_id TEXT")
    op.execute(
        "ALTER TABLE photos ADD COLUMN kind VARCHAR(16) NOT NULL DEFAULT 'work'"
    )
    op.execute("ALTER TABLE photos ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0")
    op.execute("CREATE INDEX ix_photos_master_kind ON photos (master_id, kind, sort_order)")
    op.execute("ALTER TABLE masters ADD COLUMN about TEXT")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_photos_master_kind")
    op.execute("ALTER TABLE photos DROP COLUMN IF EXISTS sort_order")
    op.execute("ALTER TABLE photos DROP COLUMN IF EXISTS kind")
    op.execute("ALTER TABLE photos DROP COLUMN IF EXISTS tg_file_id")
    op.execute("ALTER TABLE masters DROP COLUMN IF EXISTS about")

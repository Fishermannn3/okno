"""Явный признак пробного периода вместо угадывания по дате создания.

Revision ID: 0003_trial_flag
Revises: 0002_reviews
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003_trial_flag"
down_revision: str | None = "0002_reviews"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE masters ADD COLUMN is_trial BOOLEAN NOT NULL DEFAULT true")


def downgrade() -> None:
    op.execute("ALTER TABLE masters DROP COLUMN IF EXISTS is_trial")

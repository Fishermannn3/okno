"""Описание услуги: что входит, каким лаком, любые тонкости.

Revision ID: 0004_service_details
Revises: 0003_trial_flag
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0004_service_details"
down_revision: str | None = "0003_trial_flag"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE services ADD COLUMN description TEXT")


def downgrade() -> None:
    op.execute("ALTER TABLE services DROP COLUMN IF EXISTS description")

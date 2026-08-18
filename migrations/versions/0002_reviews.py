"""Отзывы после визита.

Revision ID: 0002_reviews
Revises: 0001_initial
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002_reviews"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE reviews (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            booking_id UUID NOT NULL,
            rating SMALLINT NOT NULL,
            text TEXT,
            answered_at TIMESTAMP WITH TIME ZONE,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_reviews PRIMARY KEY (id),
            CONSTRAINT ck_reviews_rating_range CHECK (rating BETWEEN 1 AND 5),
            CONSTRAINT fk_reviews_master_id_masters FOREIGN KEY(master_id)
                REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_reviews_client_id_clients FOREIGN KEY(client_id)
                REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_reviews_booking_id_bookings FOREIGN KEY(booking_id)
                REFERENCES bookings (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_reviews_booking ON reviews (booking_id)")
    op.execute("CREATE INDEX ix_reviews_master ON reviews (master_id, created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS reviews CASCADE")

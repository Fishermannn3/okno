"""Начальная схема: 21 таблица, 9 перечислений, btree_gist.

Ключевое здесь — ограничение bookings_no_overlap: EXCLUDE USING gist делает
двойную бронь физически невозможной. Проверка занятости в коде приложения не
спасает от двух клиенток, нажавших на один слот в одну секунду.

Миграция намеренно написана на голом SQL: схема снята ровно с моделей и
заморожена. Последующие миграции пишутся обычными op.* через autogenerate.

Revision ID: 0001_initial
Revises:
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.execute("CREATE TYPE actor AS ENUM ('client', 'master', 'system')")
    op.execute("CREATE TYPE booking_status AS ENUM ('pending', 'confirmed', 'completed', 'cancelled_by_client', 'cancelled_by_master', 'no_show')")
    op.execute("CREATE TYPE booking_source AS ENUM ('direct', 'master', 'waitlist', 'reactivation', 'referral', 'flash')")
    op.execute("CREATE TYPE payment_kind AS ENUM ('payment', 'prepayment', 'refund', 'forfeit', 'correction')")
    op.execute("CREATE TYPE payment_method AS ENUM ('cash', 'transfer', 'card', 'certificate')")
    op.execute("CREATE TYPE loyalty_tier AS ENUM ('newbie', 'regular', 'vip', 'dormant')")
    op.execute("CREATE TYPE waitlist_status AS ENUM ('active', 'offered', 'converted', 'expired')")
    op.execute("CREATE TYPE outbox_status AS ENUM ('scheduled', 'sending', 'sent', 'failed', 'cancelled')")
    op.execute("CREATE TYPE referral_status AS ENUM ('pending', 'rewarded', 'rejected')")
    op.execute(
        """
        CREATE TABLE clients (
            tg_user_id BIGINT,
            phone VARCHAR(20),
            name VARCHAR(120) NOT NULL,
            birthday DATE,
            is_bot_blocked BOOLEAN NOT NULL,
            consent_at TIMESTAMP WITH TIME ZONE,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_clients PRIMARY KEY (id),
            CONSTRAINT uq_clients_tg_user_id UNIQUE (tg_user_id)
        )
        """
    )
    op.execute("CREATE INDEX ix_clients_phone ON clients (phone)")
    op.execute(
        """
        CREATE TABLE masters (
            tg_user_id BIGINT NOT NULL,
            slug VARCHAR(32) NOT NULL,
            name VARCHAR(120) NOT NULL,
            city VARCHAR(120),
            tz VARCHAR(64) NOT NULL,
            phone VARCHAR(20),
            address VARCHAR(255),
            directions TEXT,
            niche VARCHAR(32),
            is_active BOOLEAN NOT NULL,
            plan_until TIMESTAMP WITH TIME ZONE,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_masters PRIMARY KEY (id),
            CONSTRAINT uq_masters_tg_user_id UNIQUE (tg_user_id),
            CONSTRAINT uq_masters_slug UNIQUE (slug)
        )
        """
    )
    op.execute(
        """
        CREATE TABLE day_closures (
            master_id BIGINT NOT NULL,
            business_date DATE NOT NULL,
            revenue_total NUMERIC(10, 2) NOT NULL,
            cash_expected NUMERIC(10, 2) NOT NULL,
            cash_counted NUMERIC(10, 2),
            cash_diff NUMERIC(10, 2) GENERATED ALWAYS AS (cash_counted - cash_expected) STORED,
            visits_done INTEGER NOT NULL,
            no_shows INTEGER NOT NULL,
            closed_at TIMESTAMP WITH TIME ZONE NOT NULL,
            CONSTRAINT pk_day_closures PRIMARY KEY (master_id, business_date),
            CONSTRAINT fk_day_closures_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE TABLE events (
            master_id BIGINT,
            client_id BIGINT,
            name VARCHAR(64) NOT NULL,
            props JSONB NOT NULL,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_events PRIMARY KEY (id),
            CONSTRAINT fk_events_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_events_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_events_name_created ON events (name, created_at)")
    op.execute(
        """
        CREATE TABLE expenses (
            master_id BIGINT NOT NULL,
            category VARCHAR(64) NOT NULL,
            amount NUMERIC(10, 2) NOT NULL,
            business_date DATE NOT NULL,
            note TEXT,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_expenses PRIMARY KEY (id),
            CONSTRAINT ck_expenses_amount_positive CHECK (amount > 0),
            CONSTRAINT fk_expenses_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_expenses_master_date ON expenses (master_id, business_date)")
    op.execute(
        """
        CREATE TABLE loyalty_settings (
            master_id BIGINT NOT NULL,
            is_enabled BOOLEAN NOT NULL,
            earn_rate NUMERIC(10, 2) NOT NULL,
            ruble_per_point NUMERIC(10, 2) NOT NULL,
            max_pay_pct NUMERIC(10, 2) NOT NULL,
            expire_days INTEGER NOT NULL,
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_loyalty_settings PRIMARY KEY (id),
            CONSTRAINT uq_loyalty_settings_master_id UNIQUE (master_id),
            CONSTRAINT fk_loyalty_settings_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE TABLE master_clients (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            tier loyalty_tier NOT NULL,
            first_visit_at TIMESTAMP WITH TIME ZONE,
            last_visit_at TIMESTAMP WITH TIME ZONE,
            visits_count INTEGER NOT NULL,
            no_show_count INTEGER NOT NULL,
            lifetime_revenue NUMERIC(10, 2) NOT NULL,
            avg_cycle_days INTEGER,
            notes TEXT,
            color_formula TEXT,
            allergies TEXT,
            marketing_opt_out BOOLEAN NOT NULL,
            ref_code VARCHAR(12),
            invited_by_client_id BIGINT,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_master_clients PRIMARY KEY (id),
            CONSTRAINT uq_master_clients_master_id_client_id UNIQUE (master_id, client_id),
            CONSTRAINT uq_master_clients_master_id_ref_code UNIQUE (master_id, ref_code),
            CONSTRAINT fk_master_clients_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_master_clients_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_master_clients_invited_by_client_id_clients FOREIGN KEY(invited_by_client_id) REFERENCES clients (id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_master_clients_master_last_visit ON master_clients (master_id, last_visit_at)")
    op.execute(
        """
        CREATE TABLE outbox (
            master_id BIGINT,
            client_id BIGINT,
            chat_id BIGINT NOT NULL,
            kind VARCHAR(48) NOT NULL,
            payload JSONB NOT NULL,
            is_marketing BOOLEAN NOT NULL,
            dedup_key VARCHAR(160) NOT NULL,
            scheduled_at TIMESTAMP WITH TIME ZONE NOT NULL,
            sent_at TIMESTAMP WITH TIME ZONE,
            status outbox_status NOT NULL,
            attempts INTEGER NOT NULL,
            error TEXT,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_outbox PRIMARY KEY (id),
            CONSTRAINT fk_outbox_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_outbox_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT uq_outbox_dedup_key UNIQUE (dedup_key)
        )
        """
    )
    op.execute("CREATE INDEX ix_outbox_due ON outbox (status, scheduled_at)")
    op.execute("CREATE INDEX ix_outbox_master ON outbox (master_id)")
    op.execute(
        """
        CREATE TABLE rewards (
            master_id BIGINT NOT NULL,
            title VARCHAR(120) NOT NULL,
            cost_points INTEGER NOT NULL,
            cost_to_master NUMERIC(10, 2) NOT NULL,
            is_active BOOLEAN NOT NULL,
            sort_order INTEGER NOT NULL,
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_rewards PRIMARY KEY (id),
            CONSTRAINT ck_rewards_cost_positive CHECK (cost_points > 0),
            CONSTRAINT fk_rewards_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_rewards_master_active ON rewards (master_id, is_active)")
    op.execute(
        """
        CREATE TABLE sales_plans (
            master_id BIGINT NOT NULL,
            period_start DATE NOT NULL,
            revenue_target NUMERIC(10, 2) NOT NULL,
            bookings_target INTEGER,
            origin VARCHAR(16) NOT NULL,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_sales_plans PRIMARY KEY (id),
            CONSTRAINT ck_sales_plans_target_non_negative CHECK (revenue_target >= 0),
            CONSTRAINT ck_sales_plans_period_starts_on_first CHECK (EXTRACT(DAY FROM period_start) = 1),
            CONSTRAINT fk_sales_plans_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE UNIQUE INDEX uq_sales_plans_master_period ON sales_plans (master_id, period_start)")
    op.execute(
        """
        CREATE TABLE services (
            master_id BIGINT NOT NULL,
            title VARCHAR(120) NOT NULL,
            price NUMERIC(10, 2) NOT NULL,
            duration_min INTEGER NOT NULL,
            buffer_min INTEGER NOT NULL,
            cycle_days INTEGER,
            is_active BOOLEAN NOT NULL,
            sort_order INTEGER NOT NULL,
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_services PRIMARY KEY (id),
            CONSTRAINT ck_services_duration_positive CHECK (duration_min > 0),
            CONSTRAINT ck_services_buffer_non_negative CHECK (buffer_min >= 0),
            CONSTRAINT ck_services_price_non_negative CHECK (price >= 0),
            CONSTRAINT fk_services_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_services_master_active ON services (master_id, is_active)")
    op.execute(
        """
        CREATE TABLE time_off (
            master_id BIGINT NOT NULL,
            starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
            ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
            reason VARCHAR(255),
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_time_off PRIMARY KEY (id),
            CONSTRAINT ck_time_off_interval_positive CHECK (ends_at > starts_at),
            CONSTRAINT fk_time_off_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute("CREATE INDEX ix_time_off_master_range ON time_off (master_id, starts_at, ends_at)")
    op.execute(
        """
        CREATE TABLE working_hours (
            master_id BIGINT NOT NULL,
            weekday SMALLINT NOT NULL,
            start_time TIME WITHOUT TIME ZONE NOT NULL,
            end_time TIME WITHOUT TIME ZONE NOT NULL,
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_working_hours PRIMARY KEY (id),
            CONSTRAINT uq_working_hours_master_id_weekday_start_time UNIQUE (master_id, weekday, start_time),
            CONSTRAINT ck_working_hours_weekday_range CHECK (weekday BETWEEN 0 AND 6),
            CONSTRAINT ck_working_hours_interval_positive CHECK (end_time > start_time),
            CONSTRAINT fk_working_hours_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        """
        CREATE TABLE bookings (
            id UUID NOT NULL,
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            service_id BIGINT NOT NULL,
            starts_at TIMESTAMP WITH TIME ZONE NOT NULL,
            ends_at TIMESTAMP WITH TIME ZONE NOT NULL,
            business_date DATE NOT NULL,
            status booking_status NOT NULL,
            source booking_source NOT NULL,
            price_amount NUMERIC(10, 2) NOT NULL,
            discount_amount NUMERIC(10, 2) NOT NULL,
            points_amount NUMERIC(10, 2) NOT NULL,
            total_due NUMERIC(10, 2) GENERATED ALWAYS AS (price_amount - discount_amount - points_amount) STORED NOT NULL,
            confirmed_at TIMESTAMP WITH TIME ZONE,
            cancelled_at TIMESTAMP WITH TIME ZONE,
            cancel_reason TEXT,
            idempotency_key VARCHAR(120),
            created_by actor NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_bookings PRIMARY KEY (id),
            CONSTRAINT ck_bookings_interval_positive CHECK (ends_at > starts_at),
            CONSTRAINT ck_bookings_discounts_within_price CHECK (price_amount >= discount_amount + points_amount),
            CONSTRAINT ck_bookings_deductions_non_negative CHECK (discount_amount >= 0 AND points_amount >= 0),
            CONSTRAINT bookings_no_overlap EXCLUDE USING gist (master_id WITH =, tstzrange(starts_at, ends_at) WITH &&) WHERE (status IN ('pending','confirmed','completed')),
            CONSTRAINT fk_bookings_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_bookings_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE RESTRICT,
            CONSTRAINT fk_bookings_service_id_services FOREIGN KEY(service_id) REFERENCES services (id) ON DELETE RESTRICT,
            CONSTRAINT uq_bookings_idempotency_key UNIQUE (idempotency_key)
        )
        """
    )
    op.execute("CREATE INDEX ix_bookings_client_starts ON bookings (client_id, starts_at)")
    op.execute("CREATE INDEX ix_bookings_master_date ON bookings (master_id, business_date)")
    op.execute("CREATE INDEX ix_bookings_master_starts ON bookings (master_id, starts_at)")
    op.execute(
        """
        CREATE TABLE payments (
            id UUID NOT NULL,
            master_id BIGINT NOT NULL,
            client_id BIGINT,
            booking_id UUID,
            reverses_id UUID,
            kind payment_kind NOT NULL,
            method payment_method NOT NULL,
            amount NUMERIC(10, 2) NOT NULL,
            direction SMALLINT NOT NULL,
            business_date DATE NOT NULL,
            paid_at TIMESTAMP WITH TIME ZONE NOT NULL,
            created_by actor NOT NULL,
            idempotency_key VARCHAR(120),
            note TEXT,
            external_id VARCHAR(120),
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_payments PRIMARY KEY (id),
            CONSTRAINT ck_payments_amount_positive CHECK (amount > 0),
            CONSTRAINT ck_payments_direction_valid CHECK (direction IN (-1, 1)),
            CONSTRAINT fk_payments_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_payments_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL,
            CONSTRAINT fk_payments_booking_id_bookings FOREIGN KEY(booking_id) REFERENCES bookings (id) ON DELETE SET NULL,
            CONSTRAINT fk_payments_reverses_id_payments FOREIGN KEY(reverses_id) REFERENCES payments (id) ON DELETE RESTRICT,
            CONSTRAINT uq_payments_idempotency_key UNIQUE (idempotency_key)
        )
        """
    )
    op.execute("CREATE INDEX ix_payments_booking ON payments (booking_id)")
    op.execute("CREATE INDEX ix_payments_master_date ON payments (master_id, business_date)")
    op.execute(
        """
        CREATE TABLE photos (
            master_id BIGINT NOT NULL,
            client_id BIGINT,
            booking_id UUID,
            s3_key VARCHAR(255) NOT NULL,
            taken_at TIMESTAMP WITH TIME ZONE,
            is_public BOOLEAN NOT NULL,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_photos PRIMARY KEY (id),
            CONSTRAINT fk_photos_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_photos_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE SET NULL,
            CONSTRAINT fk_photos_booking_id_bookings FOREIGN KEY(booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_photos_master_client ON photos (master_id, client_id)")
    op.execute(
        """
        CREATE TABLE points_lots (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            amount INTEGER NOT NULL,
            remaining INTEGER NOT NULL,
            reason VARCHAR(48) NOT NULL,
            booking_id UUID,
            earned_at TIMESTAMP WITH TIME ZONE NOT NULL,
            expires_at TIMESTAMP WITH TIME ZONE,
            id BIGSERIAL NOT NULL,
            CONSTRAINT pk_points_lots PRIMARY KEY (id),
            CONSTRAINT ck_points_lots_amount_positive CHECK (amount > 0),
            CONSTRAINT ck_points_lots_remaining_within_amount CHECK (remaining >= 0 AND remaining <= amount),
            CONSTRAINT fk_points_lots_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_points_lots_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_points_lots_booking_id_bookings FOREIGN KEY(booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_points_lots_live ON points_lots (master_id, client_id, expires_at) WHERE remaining > 0")
    op.execute(
        """
        CREATE TABLE redemptions (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            reward_id BIGINT NOT NULL,
            booking_id UUID,
            points_spent INTEGER NOT NULL,
            status VARCHAR(16) NOT NULL,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_redemptions PRIMARY KEY (id),
            CONSTRAINT fk_redemptions_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_redemptions_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_redemptions_reward_id_rewards FOREIGN KEY(reward_id) REFERENCES rewards (id) ON DELETE RESTRICT,
            CONSTRAINT fk_redemptions_booking_id_bookings FOREIGN KEY(booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE referrals (
            master_id BIGINT NOT NULL,
            inviter_client_id BIGINT NOT NULL,
            invited_client_id BIGINT NOT NULL,
            status referral_status NOT NULL,
            qualifying_booking_id UUID,
            rewarded_at TIMESTAMP WITH TIME ZONE,
            reject_reason TEXT,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_referrals PRIMARY KEY (id),
            CONSTRAINT uq_referrals_master_id_invited_client_id UNIQUE (master_id, invited_client_id),
            CONSTRAINT ck_referrals_no_self_invite CHECK (inviter_client_id <> invited_client_id),
            CONSTRAINT fk_referrals_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_referrals_inviter_client_id_clients FOREIGN KEY(inviter_client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_referrals_invited_client_id_clients FOREIGN KEY(invited_client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_referrals_qualifying_booking_id_bookings FOREIGN KEY(qualifying_booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute(
        """
        CREATE TABLE waitlist_entries (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            service_id BIGINT NOT NULL,
            date_from DATE NOT NULL,
            date_to DATE NOT NULL,
            pref_hour_from SMALLINT,
            pref_hour_to SMALLINT,
            status waitlist_status NOT NULL,
            offered_slot_start TIMESTAMP WITH TIME ZONE,
            offer_expires_at TIMESTAMP WITH TIME ZONE,
            converted_booking_id UUID,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_waitlist_entries PRIMARY KEY (id),
            CONSTRAINT ck_waitlist_entries_range_valid CHECK (date_to >= date_from),
            CONSTRAINT fk_waitlist_entries_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_waitlist_entries_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_waitlist_entries_service_id_services FOREIGN KEY(service_id) REFERENCES services (id) ON DELETE CASCADE,
            CONSTRAINT fk_waitlist_entries_converted_booking_id_bookings FOREIGN KEY(converted_booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_waitlist_master_active ON waitlist_entries (master_id, status, date_from)")
    op.execute(
        """
        CREATE TABLE points_ledger (
            master_id BIGINT NOT NULL,
            client_id BIGINT NOT NULL,
            delta INTEGER NOT NULL,
            reason VARCHAR(48) NOT NULL,
            lot_id BIGINT,
            booking_id UUID,
            redemption_id BIGINT,
            id BIGSERIAL NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_points_ledger PRIMARY KEY (id),
            CONSTRAINT fk_points_ledger_master_id_masters FOREIGN KEY(master_id) REFERENCES masters (id) ON DELETE CASCADE,
            CONSTRAINT fk_points_ledger_client_id_clients FOREIGN KEY(client_id) REFERENCES clients (id) ON DELETE CASCADE,
            CONSTRAINT fk_points_ledger_lot_id_points_lots FOREIGN KEY(lot_id) REFERENCES points_lots (id) ON DELETE SET NULL,
            CONSTRAINT fk_points_ledger_booking_id_bookings FOREIGN KEY(booking_id) REFERENCES bookings (id) ON DELETE SET NULL
        )
        """
    )
    op.execute("CREATE INDEX ix_points_ledger_master_client ON points_ledger (master_id, client_id, id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS points_ledger CASCADE")
    op.execute("DROP TABLE IF EXISTS waitlist_entries CASCADE")
    op.execute("DROP TABLE IF EXISTS referrals CASCADE")
    op.execute("DROP TABLE IF EXISTS redemptions CASCADE")
    op.execute("DROP TABLE IF EXISTS points_lots CASCADE")
    op.execute("DROP TABLE IF EXISTS photos CASCADE")
    op.execute("DROP TABLE IF EXISTS payments CASCADE")
    op.execute("DROP TABLE IF EXISTS bookings CASCADE")
    op.execute("DROP TABLE IF EXISTS working_hours CASCADE")
    op.execute("DROP TABLE IF EXISTS time_off CASCADE")
    op.execute("DROP TABLE IF EXISTS services CASCADE")
    op.execute("DROP TABLE IF EXISTS sales_plans CASCADE")
    op.execute("DROP TABLE IF EXISTS rewards CASCADE")
    op.execute("DROP TABLE IF EXISTS outbox CASCADE")
    op.execute("DROP TABLE IF EXISTS master_clients CASCADE")
    op.execute("DROP TABLE IF EXISTS loyalty_settings CASCADE")
    op.execute("DROP TABLE IF EXISTS expenses CASCADE")
    op.execute("DROP TABLE IF EXISTS events CASCADE")
    op.execute("DROP TABLE IF EXISTS day_closures CASCADE")
    op.execute("DROP TABLE IF EXISTS masters CASCADE")
    op.execute("DROP TABLE IF EXISTS clients CASCADE")
    op.execute("DROP TYPE IF EXISTS referral_status")
    op.execute("DROP TYPE IF EXISTS outbox_status")
    op.execute("DROP TYPE IF EXISTS waitlist_status")
    op.execute("DROP TYPE IF EXISTS loyalty_tier")
    op.execute("DROP TYPE IF EXISTS payment_method")
    op.execute("DROP TYPE IF EXISTS payment_kind")
    op.execute("DROP TYPE IF EXISTS booking_source")
    op.execute("DROP TYPE IF EXISTS booking_status")
    op.execute("DROP TYPE IF EXISTS actor")

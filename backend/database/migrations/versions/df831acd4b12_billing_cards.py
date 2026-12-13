"""Saved methods, renewal reminders and recoverable YooKassa requests."""
from alembic import op

revision = "df831acd4b12"
down_revision = "c6d9a1f4b827"


def upgrade():
    op.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS billing_cards jsonb")
    op.execute("ALTER TABLE bot_subscriptions ADD COLUMN IF NOT EXISTS reminded_until timestamptz")
    op.execute("ALTER TABLE saas_payments ADD COLUMN IF NOT EXISTS scoped_to_bot boolean NOT NULL DEFAULT false, ADD COLUMN IF NOT EXISTS launch_requested boolean NOT NULL DEFAULT false, ADD COLUMN IF NOT EXISTS confirmation_url text, ADD COLUMN IF NOT EXISTS renewal_disabled_at timestamptz")
    op.execute("ALTER TABLE saas_payments ADD COLUMN IF NOT EXISTS request_enc bytea, ADD COLUMN IF NOT EXISTS checked_at timestamptz")
    op.execute("UPDATE saas_payments SET scoped_to_bot=true WHERE bot_id IS NOT NULL")


def downgrade():
    op.execute("ALTER TABLE saas_payments DROP COLUMN scoped_to_bot, DROP COLUMN launch_requested, DROP COLUMN confirmation_url, DROP COLUMN renewal_disabled_at, DROP COLUMN request_enc, DROP COLUMN checked_at")
    op.execute("ALTER TABLE bot_subscriptions DROP COLUMN reminded_until")
    op.execute("ALTER TABLE users DROP COLUMN billing_cards")

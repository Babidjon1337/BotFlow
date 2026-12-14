"""Keep messenger identities scoped to one bot."""
import sqlalchemy as sa
from alembic import op

revision = "ca024df35adc"
down_revision = "ce832b9fa1d4"


def upgrade():
    op.add_column("bots", sa.Column("platform", sa.String(16), nullable=False, server_default="telegram"))
    op.execute("UPDATE bots SET platform = 'max' WHERE id IN (SELECT bot_id FROM max_bot_connections)")


def downgrade():
    op.drop_column("bots", "platform")

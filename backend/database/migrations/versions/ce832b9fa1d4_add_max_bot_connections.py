"""Store MAX bot connections separately from Telegram credentials."""

import sqlalchemy as sa
from alembic import op

revision = "ce832b9fa1d4"
down_revision = "df831acd4b12"


def upgrade():
    op.create_table(
        "max_bot_connections",
        sa.Column("bot_id", sa.Integer(), nullable=False),
        sa.Column("max_bot_id", sa.BigInteger(), nullable=False),
        sa.Column("token_enc", sa.LargeBinary(), nullable=False),
        sa.Column("webhook_secret_enc", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(["bot_id"], ["bots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("bot_id"),
        sa.UniqueConstraint("max_bot_id", name="uq_max_bot_connections_max_bot_id"),
    )


def downgrade():
    op.drop_table("max_bot_connections")

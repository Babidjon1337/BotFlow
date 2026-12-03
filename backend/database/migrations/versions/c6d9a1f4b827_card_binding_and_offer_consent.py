"""Persist YooKassa card setup and recurring consent details.

Revision ID: c6d9a1f4b827
Revises: b6c71a30d4e2
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c6d9a1f4b827"
down_revision = "b6c71a30d4e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("subscription_payment_method_title", sa.String(128), nullable=True))
    op.add_column("users", sa.Column("subscription_recurring_consent_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("saas_payments", sa.Column("offer_accepted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("saas_payments", sa.Column("offer_version", sa.String(32), nullable=True))
    op.add_column("saas_payments", sa.Column("recurring_consent_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "payment_method_setups",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("yookassa_payment_id", sa.String(64), nullable=True, unique=True),
        sa.Column("provider_payment_method_id", sa.String(128), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_payment_method_setups_user_id", "payment_method_setups", ["user_id"])
    op.create_index("ix_payment_method_setups_status", "payment_method_setups", ["status"])


def downgrade() -> None:
    op.drop_index("ix_payment_method_setups_status", table_name="payment_method_setups")
    op.drop_index("ix_payment_method_setups_user_id", table_name="payment_method_setups")
    op.drop_table("payment_method_setups")
    op.drop_column("saas_payments", "recurring_consent_at")
    op.drop_column("saas_payments", "offer_version")
    op.drop_column("saas_payments", "offer_accepted_at")
    op.drop_column("users", "subscription_recurring_consent_at")
    op.drop_column("users", "subscription_payment_method_title")

"""Track pending YooKassa status reconciliation checks.

Revision ID: b6c71a30d4e2
Revises: a7e3c9d15b24
Create Date: 2026-12-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "b6c71a30d4e2"
down_revision: Union[str, Sequence[str], None] = "a7e3c9d15b24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "client_payments",
        sa.Column("provider_status_checked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_client_payments_provider_status_checked_at",
        "client_payments",
        ["provider_status_checked_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_client_payments_provider_status_checked_at",
        table_name="client_payments",
    )
    op.drop_column("client_payments", "provider_status_checked_at")

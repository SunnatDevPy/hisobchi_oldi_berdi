"""Track who paid debts / entered cash operations; remember staff names.

Revision ID: 0007_staff_activity
Revises: 0006_nakladnoy_created_by
Create Date: 2026-12-05 19:00:00
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from database.session import upgrade_existing_schema

revision = "0007_staff_activity"
down_revision = "0006_nakladnoy_created_by"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add payer / cash-operator columns and the staff_profiles table (idempotent)."""
    bind = op.get_bind()
    if "staff_profiles" not in sa.inspect(bind).get_table_names():
        op.create_table(
            "staff_profiles",
            sa.Column("user_id", sa.BigInteger(), primary_key=True, autoincrement=False),
            sa.Column("full_name", sa.String(length=128), nullable=False, server_default=""),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        )
    upgrade_existing_schema(bind)


def downgrade() -> None:
    """Drop the staff activity columns and table."""
    op.drop_column("cash_transactions", "created_by_name")
    op.drop_column("cash_transactions", "created_by")
    op.drop_column("nakladnoy_payments", "paid_by_name")
    op.drop_column("nakladnoy_payments", "paid_by")
    op.drop_table("staff_profiles")

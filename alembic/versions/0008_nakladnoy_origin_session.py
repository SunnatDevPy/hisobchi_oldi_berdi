"""Track origin_session_id for debts paid in later sessions.

Revision ID: 0008_nakladnoy_origin_session
Revises: 0007_staff_activity
Create Date: 2026-12-06 12:45:00
"""

from __future__ import annotations

from alembic import op

from database.session import upgrade_existing_schema

revision = "0008_nakladnoy_origin_session"
down_revision = "0007_staff_activity"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nakladnoy_payments.origin_session_id and backfill historical paid debts."""
    bind = op.get_bind()
    upgrade_existing_schema(bind)


def downgrade() -> None:
    """Drop nakladnoy_payments.origin_session_id."""
    op.drop_index("ix_nakladnoy_payments_origin_session_id", table_name="nakladnoy_payments")
    op.drop_column("nakladnoy_payments", "origin_session_id")

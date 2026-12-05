"""Record which staff member submitted each nakladnoy.

Revision ID: 0006_nakladnoy_created_by
Revises: 0005_reconciliation_and_merge_logs
Create Date: 2026-12-05 16:00:00
"""

from __future__ import annotations

from alembic import op

from database.session import upgrade_existing_schema

revision = "0006_nakladnoy_created_by"
down_revision = "0005_reconciliation_and_merge_logs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add nakladnoy_payments.created_by and created_by_name (idempotent)."""
    upgrade_existing_schema(op.get_bind())


def downgrade() -> None:
    """Drop the creator columns."""
    op.drop_column("nakladnoy_payments", "created_by_name")
    op.drop_column("nakladnoy_payments", "created_by")

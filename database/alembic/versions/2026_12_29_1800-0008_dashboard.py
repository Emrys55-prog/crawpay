"""Phase 9: index for the dashboard's unfiltered payment list

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-29 18:00:00

Safe to run again: an index that already exists is skipped.
"""
from alembic import context, op
from sqlalchemy import text

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def _exists() -> bool:
    if context.is_offline_mode():
        return False
    return bool(op.get_bind().execute(text(
        "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE()"
        " AND table_name = 'transactions' AND index_name = 'idx_transactions_org_created'")).scalar())


def upgrade() -> None:
    if not _exists():
        op.execute("CREATE INDEX idx_transactions_org_created ON transactions (organization_id, created_at)")


def downgrade() -> None:
    if _exists():
        op.execute("DROP INDEX idx_transactions_org_created ON transactions")

"""Phase 5: merchant client management

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-25 12:00:00

Adds three columns to `clients`. BACK UP FIRST. Safe to run again: columns that already exist are skipped.
"""
from alembic import context, op
from sqlalchemy import text

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

COLUMNS = (
    ("previous_secret_hash", "CHAR(64) NULL DEFAULT NULL"),
    ("previous_secret_expires_at", "TIMESTAMP NULL DEFAULT NULL"),
    ("last_used_at", "TIMESTAMP NULL DEFAULT NULL"),
)


def _existing() -> set[str]:
    if context.is_offline_mode():  # `--sql` has no database to look at
        return set()
    found = op.get_bind().execute(text(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = DATABASE() AND table_name = 'clients'"))
    return {row[0].lower() for row in found}


def upgrade() -> None:
    existing = _existing()
    missing = [f"ADD COLUMN {name} {definition}" for name, definition in COLUMNS if name not in existing]
    if missing:  # one ALTER, so it applies completely or not at all
        op.execute(f"ALTER TABLE clients {', '.join(missing)}")


def downgrade() -> None:
    raise RuntimeError("Not reversible without losing data: restore the backup taken before upgrading.")

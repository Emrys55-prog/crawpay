"""Worker heartbeats for the platform health page

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-30 12:00:00
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS worker_heartbeats ("
               " name VARCHAR(40) NOT NULL PRIMARY KEY, last_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP)"
               " ENGINE=InnoDB")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS worker_heartbeats")

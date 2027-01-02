"""Encrypted last webhook error response excerpt.

Revision ID: 0010
Revises: 0009
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE webhook_deliveries ADD COLUMN last_response_enc TEXT NULL")


def downgrade() -> None:
    op.execute("ALTER TABLE webhook_deliveries DROP COLUMN last_response_enc")

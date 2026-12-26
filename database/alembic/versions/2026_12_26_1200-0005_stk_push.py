"""Phase 6: STK Push

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-26 12:00:00

BACK UP FIRST. Safe to run again: whatever already exists is skipped.
 * idempotency_key becomes case-sensitive ('abc' and 'ABC' are different keys)
 * response_code is widened: Daraja error codes such as 500.001.1001 are longer than 10 characters
 * an index for the "one push per phone" check
 * daraja_tokens: one encrypted access token per organization and environment, shared by all workers
"""
from alembic import context, op
from sqlalchemy import text

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def _has_index() -> bool:
    if context.is_offline_mode():  # `--sql` has no database to look at
        return False
    return bool(op.get_bind().execute(text(
        "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema = DATABASE()"
        " AND table_name = 'stk_requests' AND index_name = 'idx_stk_org_phone'")).scalar())


def upgrade() -> None:
    op.execute("ALTER TABLE stk_requests MODIFY idempotency_key"
               " VARCHAR(100) CHARACTER SET ascii COLLATE ascii_bin NULL DEFAULT NULL"
               " COMMENT 'Lets a merchant safely retry the same request'")
    op.execute("ALTER TABLE stk_requests MODIFY response_code VARCHAR(20) NULL DEFAULT NULL")
    if not _has_index():
        op.execute("ALTER TABLE stk_requests ADD INDEX idx_stk_org_phone (organization_id, phone, created_at)")
    op.execute(
        "CREATE TABLE IF NOT EXISTS daraja_tokens ("
        " organization_id BIGINT UNSIGNED NOT NULL,"
        " environment ENUM('sandbox', 'production') NOT NULL,"
        " token_enc TEXT NULL,"
        " expires_at DATETIME NULL,"
        " PRIMARY KEY (organization_id, environment),"
        " CONSTRAINT fk_daraja_tokens_org FOREIGN KEY (organization_id) REFERENCES organizations (id)"
        "  ON DELETE CASCADE"
        ") ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci")


def downgrade() -> None:
    raise RuntimeError("Not reversible: restore the backup taken before upgrading.")

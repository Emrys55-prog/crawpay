"""Phase 7: callbacks, results and live account requests

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-28 12:00:00

BACK UP FIRST. Safe to run again: whatever already exists is skipped.
"""
from alembic import context, op
from sqlalchemy import text

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

_TABLE = "ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci"


def _exists(view: str, table: str, column: str, name: str) -> bool:
    if context.is_offline_mode():  # `--sql` has no database to look at
        return False
    return bool(op.get_bind().execute(text(
        f"SELECT COUNT(*) FROM information_schema.{view} WHERE table_schema = DATABASE()"
        f" AND table_name = :t AND {column} = :n"), {"t": table, "n": name}).scalar())


def _column(table: str, name: str, definition: str) -> None:
    if not _exists("columns", table, "column_name", name):
        op.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def upgrade() -> None:
    _column("transactions", "outcome_reason", "VARCHAR(40) NULL")
    _column("transactions", "confirmed_at", "DATETIME NULL")
    _column("stk_requests", "next_query_at", "DATETIME NULL")
    # What the callback claimed, kept until STK Query confirms it
    _column("stk_requests", "callback_receipt", "VARCHAR(30) NULL")
    _column("stk_requests", "callback_paid_at", "DATETIME NULL")
    _column("stk_requests", "callback_success", "TINYINT(1) NOT NULL DEFAULT 0")
    if not _exists("statistics", "stk_requests", "index_name", "idx_stk_next_query"):
        op.execute("ALTER TABLE stk_requests ADD INDEX idx_stk_next_query (next_query_at)")

    # Payments started under Phase 6 are picked up by the query worker.
    op.execute("UPDATE stk_requests s JOIN transactions t ON t.stk_request_id = s.id SET s.next_query_at = NOW()"
               " WHERE t.status = 'PENDING' AND s.next_query_at IS NULL AND t.outcome_reason IS NULL")
    op.execute("UPDATE transactions SET outcome_reason = 'REFUSED' WHERE status = 'FAILED' AND outcome_reason IS NULL")

    # Which environment this database belongs to. Written by the application on first start.
    op.execute("CREATE TABLE IF NOT EXISTS deployment_identity ("
               " id TINYINT UNSIGNED NOT NULL PRIMARY KEY,"
               f" environment ENUM('sandbox', 'production') NOT NULL) {_TABLE}")
    op.execute("CREATE TABLE IF NOT EXISTS live_account_requests ("
               " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
               " organization_name VARCHAR(150) NOT NULL,"
               " contact_email VARCHAR(190) NOT NULL,"
               " contact_phone VARCHAR(20) NULL,"
               " admin_name VARCHAR(150) NOT NULL,"
               " admin_email VARCHAR(190) NOT NULL,"
               " state ENUM('pending', 'approved', 'rejected') NOT NULL DEFAULT 'pending',"
               " source_ip VARCHAR(45) NOT NULL,"
               " organization_id BIGINT UNSIGNED NULL,"
               " decided_by BIGINT UNSIGNED NULL,"
               " decided_at DATETIME NULL,"
               " created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
               " KEY idx_live_state (state, created_at),"
               " KEY idx_live_email (admin_email, state),"
               f" KEY idx_live_ip (source_ip, created_at)) {_TABLE}")


def downgrade() -> None:
    raise RuntimeError("Not reversible: restore the backup taken before upgrading.")

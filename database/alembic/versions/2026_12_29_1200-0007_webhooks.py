"""Phase 8: merchant webhooks

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-29 12:00:00

BACK UP FIRST. Safe to run again: whatever already exists is skipped.
"""
from alembic import context, op
from sqlalchemy import text

revision = "0007"
down_revision = "0006"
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
    _column("merchant_webhooks", "previous_secret_enc", "VARCHAR(512) NULL")
    _column("merchant_webhooks", "previous_secret_expires_at", "DATETIME NULL")
    _column("merchant_webhooks", "disabled_reason", "VARCHAR(30) NULL")
    _column("merchant_webhooks", "failure_notified_at", "DATETIME NULL")
    # The webhook-id header: the same on every attempt and resend.
    _column("webhook_deliveries", "event_id", "VARCHAR(40) NULL")
    if not _exists("statistics", "webhook_deliveries", "index_name", "uq_deliveries_event_id"):
        op.execute("ALTER TABLE webhook_deliveries ADD UNIQUE INDEX uq_deliveries_event_id (event_id)")
    # A test event belongs to no payment.
    op.execute("ALTER TABLE webhook_deliveries MODIFY transaction_id BIGINT UNSIGNED NULL")
    op.execute("CREATE TABLE IF NOT EXISTS webhook_attempts ("
               " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,"
               " organization_id BIGINT UNSIGNED NOT NULL,"
               " delivery_id BIGINT UNSIGNED NOT NULL,"
               " result VARCHAR(30) NOT NULL,"
               " http_status SMALLINT UNSIGNED NULL,"
               " duration_ms INT UNSIGNED NOT NULL,"
               " created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,"
               " KEY idx_attempts_delivery (delivery_id, id),"
               " CONSTRAINT fk_attempts_delivery FOREIGN KEY (delivery_id) REFERENCES webhook_deliveries (id)"
               f" ON DELETE CASCADE) {_TABLE}")


def downgrade() -> None:
    raise RuntimeError("Not reversible: restore the backup taken before upgrading.")

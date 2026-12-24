"""Phase 4: organization management

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-24 12:00:00

BACK UP FIRST: MySQL/MariaDB commit every ALTER immediately. Every statement here is safe to run again,
so after fixing a failure you can simply repeat `alembic upgrade head`.
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_TABLE = "ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci"
_NOW = "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP"
_LATER = "TIMESTAMP NULL DEFAULT NULL"

STATEMENTS = (
    "ALTER TABLE organizations MODIFY status"
    " ENUM('active', 'suspended', 'pending_deletion', 'erased') NOT NULL DEFAULT 'active'",
    "ALTER TABLE user_tokens MODIFY purpose ENUM('setup', 'reset', 'recovery') NOT NULL",
    # open_key is non-NULL only while a request is live, so the unique key allows one live request per organization.
    "CREATE TABLE IF NOT EXISTS deletion_requests ("
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,"
    " organization_id BIGINT UNSIGNED NOT NULL,"
    " requested_by BIGINT UNSIGNED NOT NULL,"
    " state ENUM('requested','confirmed','started','rejected','cancelled','restored','erased') NOT NULL DEFAULT 'requested',"
    f" created_at {_NOW},"
    f" expires_at {_NOW},"
    " decided_by BIGINT UNSIGNED NULL,"
    f" decided_at {_LATER},"
    " written_reference VARCHAR(190) NULL,"
    " message VARCHAR(2000) NULL COMMENT 'Confirmation message or rejection reason',"
    f" starts_at {_LATER},"
    f" erase_after {_LATER},"
    " open_key BIGINT UNSIGNED AS (IF(state IN ('requested','confirmed','started'), organization_id, NULL)) STORED,"
    " PRIMARY KEY (id), UNIQUE KEY uq_deletion_open (open_key), KEY idx_deletion_org (organization_id),"
    " KEY idx_deletion_state (state),"
    f" CONSTRAINT fk_deletion_org FOREIGN KEY (organization_id) REFERENCES organizations (id)) {_TABLE}",
    "CREATE TABLE IF NOT EXISTS recovery_requests ("
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,"
    " organization_id BIGINT UNSIGNED NOT NULL,"
    " user_id BIGINT UNSIGNED NOT NULL,"
    " token_hash CHAR(64) NOT NULL,"
    " state ENUM('unconfirmed','pending','approved','sent','cancelled') NOT NULL DEFAULT 'unconfirmed',"
    f" created_at {_NOW},"
    f" expires_at {_NOW},"
    " approved_by BIGINT UNSIGNED NULL,"
    " written_reference VARCHAR(190) NULL,"
    f" release_at {_LATER},"
    " PRIMARY KEY (id), UNIQUE KEY uq_recovery_token (token_hash), KEY idx_recovery_req_user (user_id),"
    " KEY idx_recovery_org (organization_id), KEY idx_recovery_state (state),"
    " CONSTRAINT fk_recovery_req_org FOREIGN KEY (organization_id) REFERENCES organizations (id),"
    f" CONSTRAINT fk_recovery_req_user FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE) {_TABLE}",
    # permissions
    "DELETE rp FROM role_permissions rp JOIN permissions p ON p.id = rp.permission_id"
    " WHERE p.name = 'platform.transactions.view'",
    "DELETE FROM permissions WHERE name = 'platform.transactions.view'",
    "INSERT IGNORE INTO permissions (name, description, scope) VALUES"
    " ('organizations.confirm_deletion', 'Confirm or reject organization deletion', 'platform'),"
    " ('organization.view', 'View the organization profile', 'organization'),"
    " ('organization.update', 'Update organization contacts', 'organization'),"
    " ('organization.delete', 'Delete or restore the organization', 'organization')",
    "INSERT IGNORE INTO role_permissions (role_id, permission_id)"
    " SELECT r.id, p.id FROM roles r CROSS JOIN permissions p"
    " WHERE r.organization_id IS NULL AND r.name = 'Super Admin' AND p.name = 'organizations.confirm_deletion'",
    "INSERT IGNORE INTO role_permissions (role_id, permission_id)"
    " SELECT r.id, p.id FROM roles r CROSS JOIN permissions p"
    " WHERE r.organization_id IS NOT NULL AND r.name = 'Client Admin' AND r.is_system = 1"
    " AND p.name IN ('organization.view', 'organization.update', 'organization.delete')",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Not reversible without losing data: restore the backup taken before upgrading.")

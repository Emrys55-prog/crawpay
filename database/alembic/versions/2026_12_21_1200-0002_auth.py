"""Phase 3: authentication and authorization schema

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-21 12:00:00

BACK UP FIRST: MySQL/MariaDB commit every ALTER immediately, so a failure half way
is not rolled back. Existing rows in `sessions` are deleted (they are PHP-era).
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_TABLE = "ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci"
_OWNER = "FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE"

STATEMENTS = (
    # sessions
    "DELETE FROM sessions",
    # The baseline declared expires_at as a bare `TIMESTAMP NOT NULL`. On servers where timestamp defaults are implicit
    # that column silently got the default '0000-00-00 00:00:00', and strict mode (NO_ZERO_DATE) then refuses ANY
    # later ALTER of the table with error 1067. Give it a real default first.
    "ALTER TABLE sessions MODIFY expires_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP",
    "ALTER TABLE sessions DROP FOREIGN KEY fk_sessions_user",
    "ALTER TABLE sessions DROP COLUMN payload,"
    " MODIFY user_id BIGINT UNSIGNED NOT NULL,"
    " MODIFY id CHAR(64) NOT NULL COMMENT 'SHA-256 of the session token',"
    " ADD COLUMN password_confirmed_at TIMESTAMP NULL DEFAULT NULL,"
    " ADD COLUMN mfa_verified_at TIMESTAMP NULL DEFAULT NULL",
    f"ALTER TABLE sessions ADD CONSTRAINT fk_sessions_user {_OWNER}",
    # users
    "ALTER TABLE users MODIFY password_hash VARCHAR(255) NULL COMMENT 'Argon2id; NULL until setup is completed',"
    " ADD COLUMN password_changed_at TIMESTAMP NULL DEFAULT NULL",
    # new tables
    "CREATE TABLE user_tokens ("
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,"
    " user_id BIGINT UNSIGNED NOT NULL,"
    " token_hash CHAR(64) NOT NULL,"
    " purpose ENUM('setup', 'reset') NOT NULL,"
    " created_by BIGINT UNSIGNED NULL,"
    " expires_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    " used_at TIMESTAMP NULL DEFAULT NULL,"
    " created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    " PRIMARY KEY (id), UNIQUE KEY uq_user_tokens_hash (token_hash), KEY idx_user_tokens_user (user_id),"
    f" CONSTRAINT fk_user_tokens_user {_OWNER}) {_TABLE}",
    "CREATE TABLE user_mfa ("
    " user_id BIGINT UNSIGNED NOT NULL,"
    " totp_secret_enc VARCHAR(512) NOT NULL,"
    " confirmed_at TIMESTAMP NULL DEFAULT NULL,"
    " last_used_step BIGINT UNSIGNED NOT NULL DEFAULT 0,"
    " created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    f" PRIMARY KEY (user_id), CONSTRAINT fk_user_mfa_user {_OWNER}) {_TABLE}",
    "CREATE TABLE mfa_recovery_codes ("
    " id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,"
    " user_id BIGINT UNSIGNED NOT NULL,"
    " code_hash CHAR(64) NOT NULL,"
    " used_at TIMESTAMP NULL DEFAULT NULL,"
    " created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,"
    " PRIMARY KEY (id), KEY idx_recovery_user (user_id),"
    f" CONSTRAINT fk_recovery_user {_OWNER}) {_TABLE}",
    # permissions
    "INSERT IGNORE INTO permissions (name, description, scope) VALUES"
    " ('platform.users.manage', 'Manage platform users', 'platform'),"
    " ('platform.transactions.view', 'View transactions across organizations', 'platform'),"
    " ('platform.audit_logs.view', 'View platform audit logs', 'platform'),"
    " ('roles.delete', 'Delete roles', 'organization')",
    # Super Admin: platform permissions only
    "DELETE rp FROM role_permissions rp JOIN roles r ON r.id = rp.role_id"
    " JOIN permissions p ON p.id = rp.permission_id"
    " WHERE r.organization_id IS NULL AND r.name = 'Super Admin' AND p.scope = 'organization'",
    "INSERT IGNORE INTO role_permissions (role_id, permission_id)"
    " SELECT r.id, p.id FROM roles r CROSS JOIN permissions p"
    " WHERE r.organization_id IS NULL AND r.name = 'Super Admin' AND p.scope = 'platform'",
    "INSERT IGNORE INTO role_permissions (role_id, permission_id)"
    " SELECT r.id, p.id FROM roles r CROSS JOIN permissions p"
    " WHERE r.organization_id IS NOT NULL AND r.name = 'Client Admin' AND r.is_system = 1 AND p.name = 'roles.delete'",
)


def upgrade() -> None:
    for statement in STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError("Not reversible without losing data: restore the backup taken before upgrading.")

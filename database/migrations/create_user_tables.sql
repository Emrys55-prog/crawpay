-- Dashboard users.
-- organization_id is NULL only for platform-level users (Super Admin).
-- The application must make sure every Client Admin and organization user
-- has an organization_id.
-- Email is unique across the whole platform so login needs only email + password.
--
-- scope_key = the user's organization id, or 0 for a platform user. It exists so
-- that user_roles can use composite foreign keys that make it impossible to give
-- a user a role from a different organization (see user_roles).
--
-- fk_users_organization uses ON UPDATE RESTRICT (not CASCADE) on purpose: MySQL and
-- MariaDB do not allow a generated column (scope_key) to be built from a column
-- that has a cascading foreign key. Organization ids never change.

CREATE TABLE users (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id BIGINT UNSIGNED NULL,
    name            VARCHAR(150)    NOT NULL,
    email           VARCHAR(190)    NOT NULL,
    password_hash   VARCHAR(255)    NOT NULL COMMENT 'password_hash() output, never a plain password',
    status          ENUM('active', 'disabled') NOT NULL DEFAULT 'active',
    last_login_at   TIMESTAMP       NULL DEFAULT NULL,
    scope_key       BIGINT UNSIGNED AS (IFNULL(organization_id, 0)) STORED,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_users_email (email),
    UNIQUE KEY uq_users_id_scope (id, scope_key),
    KEY idx_users_organization (organization_id),

    CONSTRAINT fk_users_organization
        FOREIGN KEY (organization_id) REFERENCES organizations (id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
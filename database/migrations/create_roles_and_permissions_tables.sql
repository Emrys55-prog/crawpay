-- Role-based access control.
--
-- permissions : fixed list of actions the platform knows about (seeded).
--               scope 'platform' = only meaningful for platform roles.
-- roles       : organization_id NULL  = platform role (e.g. Super Admin)
--               organization_id = X   = role defined by organization X
-- user_roles  : the database itself guarantees a user and a role share the same
--               scope (same organization, or both platform). See the composite
--               foreign keys below.
--
-- NOT enforced by the database (the Phase 3 authorization code must do it, with tests):
--   * an organization role may only hold permissions with scope 'organization'
--     (platform roles may hold both kinds).

CREATE TABLE permissions (
    id          BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    name        VARCHAR(100)    NOT NULL COMMENT 'e.g. transactions.view',
    description VARCHAR(255)    NULL,
    scope       ENUM('platform', 'organization') NOT NULL DEFAULT 'organization',
    created_at  TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_permissions_name (name)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE roles (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id BIGINT UNSIGNED NULL COMMENT 'NULL = platform-level role',
    name            VARCHAR(100)    NOT NULL,
    description     VARCHAR(255)    NULL,
    is_system       TINYINT(1)      NOT NULL DEFAULT 0 COMMENT '1 = built in, not deletable',
    -- Organization id, or 0 for a platform role. MySQL treats NULLs as distinct in
    -- unique indexes, so without this two platform roles with the same name would
    -- slip through. It is also what user_roles checks against.
    scope_key       BIGINT UNSIGNED AS (IFNULL(organization_id, 0)) STORED,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_roles_scope_name (scope_key, name),
    UNIQUE KEY uq_roles_id_scope (id, scope_key),
    KEY idx_roles_organization (organization_id),

    -- ON UPDATE RESTRICT (not CASCADE) on purpose: MySQL/MariaDB do not allow a
    -- generated column (scope_key) to be built from a column with a cascading
    -- foreign key. Organization ids never change, so nothing is lost.
    CONSTRAINT fk_roles_organization
        FOREIGN KEY (organization_id) REFERENCES organizations (id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

-- scope_key here is NOT generated: the application supplies it, and the two
-- composite foreign keys force it to equal BOTH the user's scope and the role's
-- scope. So an organization user cannot receive another organization's role or a
-- platform role, and a platform user cannot receive an organization role.
CREATE TABLE user_roles (
    user_id     BIGINT UNSIGNED NOT NULL,
    role_id     BIGINT UNSIGNED NOT NULL,
    scope_key   BIGINT UNSIGNED NOT NULL COMMENT 'Organization id of both user and role; 0 = platform',
    assigned_at TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (user_id, role_id),
    KEY idx_user_roles_user_scope (user_id, scope_key),
    KEY idx_user_roles_role_scope (role_id, scope_key),

    CONSTRAINT fk_user_roles_user
        FOREIGN KEY (user_id, scope_key) REFERENCES users (id, scope_key)
        ON DELETE CASCADE ON UPDATE RESTRICT,
    CONSTRAINT fk_user_roles_role
        FOREIGN KEY (role_id, scope_key) REFERENCES roles (id, scope_key)
        ON DELETE CASCADE ON UPDATE RESTRICT
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE role_permissions (
    role_id       BIGINT UNSIGNED NOT NULL,
    permission_id BIGINT UNSIGNED NOT NULL,

    PRIMARY KEY (role_id, permission_id),
    KEY idx_role_permissions_permission (permission_id),

    CONSTRAINT fk_role_permissions_role       FOREIGN KEY (role_id)       REFERENCES roles (id)       ON DELETE CASCADE,
    CONSTRAINT fk_role_permissions_permission FOREIGN KEY (permission_id) REFERENCES permissions (id) ON DELETE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
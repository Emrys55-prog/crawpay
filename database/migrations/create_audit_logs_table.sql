-- Who did what, and when. Append-only: the application only inserts here.
-- organization_id and user_id are NULL for platform-level or system actions.
-- No foreign keys on purpose: the history must survive even if related
-- records change. NEVER put secrets or passwords in `details`.

CREATE TABLE audit_logs (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id BIGINT UNSIGNED NULL,
    user_id         BIGINT UNSIGNED NULL,
    action          VARCHAR(100)    NOT NULL COMMENT 'e.g. organization.suspended',
    resource_type   VARCHAR(50)     NULL,
    resource_id     VARCHAR(64)     NULL,
    details         TEXT            NULL COMMENT 'Short JSON/text context, no secrets',
    ip_address      VARCHAR(45)     NULL,
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    KEY idx_audit_org_created (organization_id, created_at),
    KEY idx_audit_user (user_id),
    KEY idx_audit_action (action)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
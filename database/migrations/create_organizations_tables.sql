-- Organizations are the tenants of MPESA APP.
-- Every organization-owned record elsewhere carries organization_id.

CREATE TABLE organizations (
    id              BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    name            VARCHAR(150)    NOT NULL,
    reference       VARCHAR(100)    NULL COMMENT 'Registration or internal reference',
    contact_email   VARCHAR(190)    NOT NULL,
    contact_phone   VARCHAR(20)     NULL,
    status          ENUM('active', 'suspended') NOT NULL DEFAULT 'active',
    created_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at      TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_organizations_name (name),
    KEY idx_organizations_status (status)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
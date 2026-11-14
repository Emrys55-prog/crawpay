-- Merchant clients: external websites/apps that call the MPESA APP API.
-- Each client belongs to exactly one organization.
--
-- API credentials:
--   api_key_id      public identifier sent with every request (looked up by this)
--   api_secret_hash HASH of the secret. The plain secret is shown once at
--                   creation and never stored.
-- environment decides which of the organization's Daraja credential sets
-- (sandbox or production) this client's payments use.
--
-- uq_clients_org_id_id exists so child tables can use composite foreign keys
-- (organization_id, client_id) -> clients, which makes it impossible to attach a
-- record to a client that belongs to a different organization.

CREATE TABLE clients (
    id                    BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id       BIGINT UNSIGNED NOT NULL,
    name                  VARCHAR(150)    NOT NULL,
    website_url           VARCHAR(255)    NULL,
    environment           ENUM('sandbox', 'production') NOT NULL DEFAULT 'sandbox',
    api_key_id            VARCHAR(64)     NOT NULL,
    api_secret_hash       VARCHAR(255)    NOT NULL,
    credentials_rotated_at TIMESTAMP      NULL DEFAULT NULL,
    status                ENUM('active', 'disabled') NOT NULL DEFAULT 'active',
    created_at            TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at            TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_clients_api_key_id (api_key_id),
    UNIQUE KEY uq_clients_org_name (organization_id, name),
    UNIQUE KEY uq_clients_org_id_id (organization_id, id),

    CONSTRAINT fk_clients_organization
        FOREIGN KEY (organization_id) REFERENCES organizations (id)
        ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
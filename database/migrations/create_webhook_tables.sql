-- Merchant webhooks, split into two tables:
--   merchant_webhooks  : the configured endpoint for a client (settings)
--   webhook_deliveries : every notification we try to send (attempt history)
--
-- A failed delivery never changes the recorded payment.
-- signing_secret_enc is ENCRYPTED with EncryptionService (same payload format
-- as organization_credentials), because the app must use the real secret to
-- sign outgoing notifications.
--
-- Tenant safety: a delivery's webhook and transaction must belong to the SAME
-- client (composite foreign keys), and that client must belong to the same
-- organization. A notification can therefore never be sent through another
-- client's or another organization's endpoint.
--
-- Outbound URL safety (HTTPS only, no private/internal addresses, redirect
-- checks, timeouts) cannot be enforced by the database; it is a Phase 8 task in
-- the delivery code.

CREATE TABLE merchant_webhooks (
    id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id    BIGINT UNSIGNED NOT NULL,
    client_id          BIGINT UNSIGNED NOT NULL,
    url                VARCHAR(500)    NOT NULL,
    signing_secret_enc VARCHAR(512)    NOT NULL,
    key_version        SMALLINT UNSIGNED NOT NULL,
    is_active          TINYINT(1)      NOT NULL DEFAULT 1,
    created_at         TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_webhooks_client (client_id),   -- one endpoint per client for the MVP
    -- Target for the composite foreign key from webhook_deliveries.
    UNIQUE KEY uq_webhooks_client_id_id (client_id, id),
    KEY idx_webhooks_org_client (organization_id, client_id),

    CONSTRAINT fk_webhooks_org_client
        FOREIGN KEY (organization_id, client_id) REFERENCES clients (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE webhook_deliveries (
    id               BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id  BIGINT UNSIGNED NOT NULL,
    client_id        BIGINT UNSIGNED NOT NULL,
    webhook_id       BIGINT UNSIGNED NOT NULL,
    transaction_id   BIGINT UNSIGNED NOT NULL,
    event            VARCHAR(50)     NOT NULL COMMENT 'e.g. payment.succeeded',
    payload          LONGTEXT        NOT NULL COMMENT 'Exact body sent to the merchant',
    status           ENUM('PENDING','DELIVERED','FAILED','EXHAUSTED') NOT NULL DEFAULT 'PENDING',
    attempts         INT UNSIGNED    NOT NULL DEFAULT 0,
    last_http_status SMALLINT UNSIGNED NULL,
    last_error       VARCHAR(500)    NULL,
    next_attempt_at  DATETIME        NULL,
    delivered_at     TIMESTAMP       NULL DEFAULT NULL,
    created_at       TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    -- At most one delivery record per transaction, endpoint and event.
    UNIQUE KEY uq_deliveries_unique_event (transaction_id, webhook_id, event),
    KEY idx_deliveries_retry (status, next_attempt_at),
    KEY idx_deliveries_org_created (organization_id, created_at),
    KEY idx_deliveries_org_client (organization_id, client_id),
    KEY idx_deliveries_client_webhook (client_id, webhook_id),
    KEY idx_deliveries_client_txn (client_id, transaction_id),

    CONSTRAINT fk_deliveries_org_client
        FOREIGN KEY (organization_id, client_id) REFERENCES clients (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_deliveries_client_webhook
        FOREIGN KEY (client_id, webhook_id) REFERENCES merchant_webhooks (client_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_deliveries_client_txn
        FOREIGN KEY (client_id, transaction_id) REFERENCES transactions (client_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
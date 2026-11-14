-- STK Push initiation attempts. One row per attempt to start a payment.
-- Answers: "Did we try to start an STK Push, and what happened at initiation?"
-- Not the payment result (that lives in `transactions`).
--
-- status:
--   RECEIVED   request accepted from the merchant and stored
--   VALIDATING input being checked
--   INITIATED  sent to Daraja, waiting for its answer
--   ACCEPTED   Daraja accepted the push (does NOT mean the customer paid)
--   FAILED     rejected by validation or by Daraja
--   UNKNOWN    no clear answer (e.g. timeout); reconcile with the STK Query API
--
-- Tenant safety: (organization_id, client_id) must match a real client OF THAT
-- organization, enforced by the composite foreign key below.
--
-- Idempotency: a retry with the same (client_id, idempotency_key) can never create
-- a second row. request_hash fingerprints the original request so the application
-- can tell a genuine retry (same hash: return the original) from a misuse of the
-- key (different hash: reject with a conflict). The application decides how long a
-- key stays reserved.

CREATE TABLE stk_requests (
    id                   BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id      BIGINT UNSIGNED NOT NULL,
    client_id            BIGINT UNSIGNED NOT NULL,
    environment          ENUM('sandbox', 'production') NOT NULL,

    merchant_reference   VARCHAR(100)    NOT NULL COMMENT 'The merchant''s own order/reference',
    idempotency_key      VARCHAR(100)    NULL     COMMENT 'Lets a merchant safely retry the same request',
    request_hash         CHAR(64)        NOT NULL COMMENT 'SHA-256 of the normalised request fields (phone, amount, references)',
    phone                VARCHAR(15)     NOT NULL COMMENT 'Normalised 2547XXXXXXXX or 2541XXXXXXXX',
    amount               DECIMAL(12,2)   NOT NULL,
    account_reference    VARCHAR(50)     NULL,
    transaction_desc     VARCHAR(100)    NULL,

    status               ENUM('RECEIVED','VALIDATING','INITIATED','ACCEPTED','FAILED','UNKNOWN')
                                         NOT NULL DEFAULT 'RECEIVED',

    -- Unguessable value placed in this request's callback URL. A callback must
    -- present it, so random requests cannot pose as Safaricom callbacks.
    callback_token       CHAR(64)        NOT NULL,

    -- Filled from Daraja's response
    checkout_request_id  VARCHAR(100)    NULL,
    merchant_request_id  VARCHAR(100)    NULL,
    response_code        VARCHAR(10)     NULL,
    response_description VARCHAR(255)    NULL,
    error_message        VARCHAR(255)    NULL,

    -- Reconciliation (STK Query API) bookkeeping
    last_queried_at      TIMESTAMP       NULL DEFAULT NULL,
    query_attempts       SMALLINT UNSIGNED NOT NULL DEFAULT 0,

    created_at           TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at           TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_stk_callback_token (callback_token),
    -- NULLs are allowed many times; once set, a checkout id can appear only once.
    UNIQUE KEY uq_stk_checkout_request_id (checkout_request_id),
    UNIQUE KEY uq_stk_client_idempotency (client_id, idempotency_key),
    -- Targets for composite foreign keys from transactions and callbacks.
    UNIQUE KEY uq_stk_org_id_id (organization_id, id),
    UNIQUE KEY uq_stk_client_id_id (client_id, id),
    KEY idx_stk_org_client (organization_id, client_id),
    KEY idx_stk_org_created (organization_id, created_at),
    KEY idx_stk_merchant_request_id (merchant_request_id),
    -- Used by the reconciliation job to find requests that need checking.
    KEY idx_stk_reconcile (status, last_queried_at),

    CONSTRAINT fk_stk_org_client
        FOREIGN KEY (organization_id, client_id) REFERENCES clients (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,

    CONSTRAINT chk_stk_amount_positive CHECK (amount > 0),
    CONSTRAINT chk_stk_phone_format    CHECK (phone REGEXP '^254[17][0-9]{8}$')
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
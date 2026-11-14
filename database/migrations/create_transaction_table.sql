-- The payment outcome for an STK request. Separate from stk_requests.
--
-- Duplicate protection (the database enforces it, not just the code):
--   * stk_request_id is UNIQUE  -> one transaction per STK request
--   * receipt_number is UNIQUE  -> one transaction per Safaricom receipt
--     (NULL for payments that never completed; many NULLs are allowed)
--
-- Tenant safety (composite foreign keys): the transaction's organization, client
-- and STK request must all belong together. A transaction can never point at a
-- client from another organization, nor at an STK request that was created by a
-- different client or organization.
--
-- status: PENDING (waiting for callback), SUCCESS, FAILED, CANCELLED (customer
-- cancelled), TIMEOUT (customer did not respond). result_code and
-- result_description keep Safaricom's exact answer. Status changes should only go
-- forward from PENDING; the application must update with "WHERE status = 'PENDING'".

CREATE TABLE transactions (
    id                 BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id    BIGINT UNSIGNED NOT NULL,
    client_id          BIGINT UNSIGNED NOT NULL,
    stk_request_id     BIGINT UNSIGNED NOT NULL,

    merchant_reference VARCHAR(100)    NOT NULL,
    receipt_number     VARCHAR(30)     NULL,
    phone              VARCHAR(15)     NOT NULL,
    amount             DECIMAL(12,2)   NOT NULL,
    status             ENUM('PENDING','SUCCESS','FAILED','CANCELLED','TIMEOUT') NOT NULL DEFAULT 'PENDING',
    result_code        INT             NULL,
    result_description VARCHAR(255)    NULL,
    transaction_date   DATETIME        NULL COMMENT 'Time Safaricom reports for the payment',

    created_at         TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at         TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    UNIQUE KEY uq_transactions_stk_request (stk_request_id),
    UNIQUE KEY uq_transactions_receipt (receipt_number),
    -- Target for the composite foreign key from webhook_deliveries.
    UNIQUE KEY uq_transactions_client_id_id (client_id, id),
    KEY idx_transactions_org_client (organization_id, client_id),
    KEY idx_transactions_org_stk (organization_id, stk_request_id),
    KEY idx_transactions_client_stk (client_id, stk_request_id),
    KEY idx_transactions_org_status_created (organization_id, status, created_at),
    KEY idx_transactions_org_reference (organization_id, merchant_reference),
    -- Used by the reconciliation job (across all organizations).
    KEY idx_transactions_status_created (status, created_at),

    CONSTRAINT fk_txn_org_client
        FOREIGN KEY (organization_id, client_id) REFERENCES clients (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_txn_org_stk
        FOREIGN KEY (organization_id, stk_request_id) REFERENCES stk_requests (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,
    CONSTRAINT fk_txn_client_stk
        FOREIGN KEY (client_id, stk_request_id) REFERENCES stk_requests (client_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,

    CONSTRAINT chk_txn_amount_positive CHECK (amount > 0)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
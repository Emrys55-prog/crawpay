-- Every Safaricom callback received, stored exactly as received, before any
-- processing. If processing fails, the original payload is still here to retry.
--
-- stk_request_id / organization_id are NULL until the callback has been matched
-- to a request, and stay NULL if it never matches. They are set TOGETHER (CHECK
-- below), and the composite foreign key guarantees the organization really owns
-- that STK request.
--
-- processing_status:
--   RECEIVED  stored, not yet processed
--   PROCESSED handled successfully
--   FAILED    processing failed; may be retried (see attempts / next_retry_at)
--   IGNORED   could not be matched or is a duplicate with nothing to do
--
-- Duplicate payments are prevented by the unique keys on `transactions`
-- (one per STK request, one per receipt number), not by this table.

CREATE TABLE callbacks (
    id                  BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    organization_id     BIGINT UNSIGNED NULL,
    stk_request_id      BIGINT UNSIGNED NULL,
    checkout_request_id VARCHAR(100)    NULL,
    raw_payload         LONGTEXT        NOT NULL COMMENT 'Original callback body, untouched',
    payload_hash        CHAR(64)        NOT NULL COMMENT 'SHA-256 of raw_payload',
    source_ip           VARCHAR(45)     NULL,
    processing_status   ENUM('RECEIVED','PROCESSED','FAILED','IGNORED') NOT NULL DEFAULT 'RECEIVED',
    attempts            INT UNSIGNED    NOT NULL DEFAULT 0,
    last_error          VARCHAR(500)    NULL,
    next_retry_at       DATETIME        NULL,
    processed_at        TIMESTAMP       NULL DEFAULT NULL,
    received_at         TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    KEY idx_callbacks_stk_request (stk_request_id),
    KEY idx_callbacks_org_stk (organization_id, stk_request_id),
    KEY idx_callbacks_checkout (checkout_request_id),
    KEY idx_callbacks_hash (payload_hash),
    KEY idx_callbacks_recovery (processing_status, next_retry_at),
    KEY idx_callbacks_org_received (organization_id, received_at),

    CONSTRAINT fk_callbacks_org_stk
        FOREIGN KEY (organization_id, stk_request_id) REFERENCES stk_requests (organization_id, id)
        ON DELETE RESTRICT ON UPDATE RESTRICT,

    CONSTRAINT chk_callbacks_matched_together CHECK (
        (organization_id IS NULL AND stk_request_id IS NULL)
        OR (organization_id IS NOT NULL AND stk_request_id IS NOT NULL)
    )
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;
-- Per-organization Daraja credentials.
--
-- Requires the `organizations` table to exist first (adjust the id type below
-- if yours is not BIGINT UNSIGNED).
--
-- Secrets (consumer key, consumer secret, passkey) are stored ENCRYPTED by
-- App\Services\Security\EncryptionService. Never write plain values here.
-- Shortcode and till are not secret and stay as plain columns.
--
-- Kept separate from `organizations` so that a SELECT * on organizations can
-- never pull secrets by accident.

CREATE TABLE organization_credentials (
    id                  BIGINT UNSIGNED  NOT NULL AUTO_INCREMENT,
    organization_id     BIGINT UNSIGNED  NOT NULL,
    environment         ENUM('sandbox', 'production') NOT NULL,

    -- Plain, non-secret Daraja settings
    shortcode           VARCHAR(20)      NOT NULL COMMENT 'BusinessShortCode (store/HO number for Buy Goods)',
    till_number         VARCHAR(20)      NOT NULL COMMENT 'PartyB (till number for Buy Goods)',
    transaction_type    VARCHAR(40)      NOT NULL DEFAULT 'CustomerBuyGoodsOnline',

    -- Encrypted secrets: payload format v<version>:<base64(nonce+ciphertext)>
    consumer_key_enc    VARCHAR(512)     NOT NULL,
    consumer_secret_enc VARCHAR(512)     NOT NULL,
    passkey_enc         VARCHAR(512)     NOT NULL,

    -- Last 4 characters of the consumer key, so the dashboard can show a masked
    -- value without decrypting anything.
    consumer_key_hint   CHAR(4)          NOT NULL,

    -- Key version all three secrets in this row were encrypted with.
    -- Used to find rows that still need re-encryption after a key rotation.
    key_version         SMALLINT UNSIGNED NOT NULL,

    is_active           TINYINT(1)       NOT NULL DEFAULT 1,
    created_by          BIGINT UNSIGNED  NULL COMMENT 'users.id; add a foreign key once users exists',
    rotated_at          TIMESTAMP        NULL DEFAULT NULL,
    created_at          TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at          TIMESTAMP        NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,

    PRIMARY KEY (id),

    -- One credential set per organization per environment.
    UNIQUE KEY uq_org_credentials_org_env (organization_id, environment),

    -- Finds rows to re-encrypt after a key rotation.
    KEY idx_org_credentials_key_version (key_version),

    CONSTRAINT fk_org_credentials_organization
        FOREIGN KEY (organization_id) REFERENCES organizations (id)
        ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

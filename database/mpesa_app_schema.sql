-- MPESA APP: full schema + seed data, in dependency order.
-- Built from database/migrations/*.sql and database/seeders/*.sql.
-- Import into an EMPTY database (select mpesa_app in phpMyAdmin first, then Import).
-- Tested on MariaDB 10.11 and MySQL 8.0. Needs MySQL 8.0.16+ or MariaDB 10.2.1+ for CHECK constraints.

-- ===== migrations/2026_11_12_090100_create_organizations_table.sql =====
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

-- ===== migrations/2026_11_12_090200_create_users_table.sql =====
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

-- ===== migrations/2026_11_12_090300_create_roles_and_permissions_tables.sql =====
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

-- ===== migrations/2026_11_12_090400_create_clients_table.sql =====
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

-- ===== migrations/2026_11_12_100000_create_organization_credentials_table.sql =====
-- Per-organization Daraja credentials.
--
-- Requires the `organizations` and `users` tables to exist first.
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
    created_by          BIGINT UNSIGNED  NULL COMMENT 'users.id of whoever saved the credentials',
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
        ON DELETE RESTRICT ON UPDATE CASCADE,

    CONSTRAINT fk_org_credentials_created_by
        FOREIGN KEY (created_by) REFERENCES users (id)
        ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

-- ===== migrations/2026_11_12_100100_create_stk_requests_table.sql =====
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

-- ===== migrations/2026_11_12_100200_create_callbacks_table.sql =====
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

-- ===== migrations/2026_11_12_100300_create_transactions_table.sql =====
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

-- ===== migrations/2026_11_12_100400_create_webhook_tables.sql =====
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

-- ===== migrations/2026_11_12_100500_create_audit_logs_table.sql =====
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

-- ===== migrations/2026_11_14_100000_create_sessions_and_login_attempts_tables.sql =====
-- Dashboard sessions and login throttling.
--
-- sessions : server-side session storage, so sessions work across several app
--   servers (PHP's default file sessions do not) and expired sessions are
--   rejected by the application whether or not cleanup has run yet.
--   * id stores the SHA-256 of the PHP session id, never the id itself, so a
--     leaked database copy does not hand out live sessions.
--   * last_activity enforces the idle timeout; expires_at the absolute lifetime.
--   * Keep only the user id in the session data. Load role and organization from
--     the database on every request so suspensions take effect immediately.
--
-- login_attempts : recent sign-in attempts, used to rate-limit and temporarily
--   lock out by email and by IP address. Purge old rows with a scheduled job.

CREATE TABLE sessions (
    id            CHAR(64)        NOT NULL COMMENT 'SHA-256 of the PHP session id',
    user_id       BIGINT UNSIGNED NULL,
    payload       LONGBLOB        NOT NULL,
    ip_address    VARCHAR(45)     NULL,
    user_agent    VARCHAR(255)    NULL,
    created_at    TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    last_activity TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,
    expires_at    TIMESTAMP       NOT NULL,

    PRIMARY KEY (id),
    KEY idx_sessions_user (user_id),
    KEY idx_sessions_last_activity (last_activity),
    KEY idx_sessions_expires (expires_at),

    CONSTRAINT fk_sessions_user
        FOREIGN KEY (user_id) REFERENCES users (id)
        ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

CREATE TABLE login_attempts (
    id           BIGINT UNSIGNED NOT NULL AUTO_INCREMENT,
    email        VARCHAR(190)    NOT NULL COMMENT 'Lower-cased email as typed',
    ip_address   VARCHAR(45)     NOT NULL,
    succeeded    TINYINT(1)      NOT NULL DEFAULT 0,
    attempted_at TIMESTAMP       NOT NULL DEFAULT CURRENT_TIMESTAMP,

    PRIMARY KEY (id),
    KEY idx_login_attempts_email (email, attempted_at),
    KEY idx_login_attempts_ip (ip_address, attempted_at)
) ENGINE = InnoDB DEFAULT CHARSET = utf8mb4 COLLATE = utf8mb4_unicode_ci;

-- ===== seeders/2026_11_12_110000_seed_permissions_and_super_admin_role.sql =====
-- Seeds the fixed permission list and the platform "Super Admin" role.
-- Safe to run more than once (INSERT IGNORE on unique names).
--
-- Deliberately NOT seeded:
--   * Any user or password. Create the first Super Admin with a script that
--     hashes a password you choose; never put credentials in a seed file.
--   * "Client Admin": this is created per organization (with the permissions
--     below that have scope 'organization') when an organization is created.

INSERT IGNORE INTO permissions (name, description, scope) VALUES
    ('organizations.view',       'View organizations',                    'platform'),
    ('organizations.create',     'Register organizations',                'platform'),
    ('organizations.update',     'Update organization details',           'platform'),
    ('organizations.suspend',    'Suspend or reactivate organizations',   'platform'),

    ('clients.view',             'View merchant clients',                 'organization'),
    ('clients.create',           'Register merchant clients',             'organization'),
    ('clients.update',           'Update merchant clients',               'organization'),
    ('clients.revoke_credentials','Rotate or revoke client API credentials','organization'),

    ('transactions.view',        'View the transaction list',             'organization'),
    ('transactions.view_details','View transaction details',              'organization'),
    ('transactions.export',      'Export transactions',                   'organization'),

    ('users.view',               'View users',                            'organization'),
    ('users.create',             'Create users',                          'organization'),
    ('users.update',             'Update users',                          'organization'),
    ('users.disable',            'Disable users',                         'organization'),

    ('roles.view',               'View roles',                            'organization'),
    ('roles.create',             'Create roles',                          'organization'),
    ('roles.update',             'Update roles',                          'organization'),
    ('roles.assign',             'Assign roles to users',                 'organization'),

    ('payments.view',            'View payment settings',                 'organization'),
    ('payments.initiate',        'Initiate payments from the dashboard',  'organization'),
    ('payments.configure',       'Configure M-Pesa credentials',          'organization'),

    ('audit_logs.view',          'View audit logs',                       'organization');

INSERT IGNORE INTO roles (organization_id, name, description, is_system)
VALUES (NULL, 'Super Admin', 'Platform administrator', 1);

-- Super Admin receives every permission.
INSERT IGNORE INTO role_permissions (role_id, permission_id)
SELECT r.id, p.id
  FROM roles r
 CROSS JOIN permissions p
 WHERE r.organization_id IS NULL AND r.name = 'Super Admin';
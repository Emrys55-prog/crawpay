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
"""Application settings, read from environment variables and the .env file.

Deployment-wide settings live here. Per-organization Daraja credentials do NOT:
they are stored encrypted in the database (see app/services/mpesa/credentials.py).
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
# Each deployment has its own file: set APP_ENV_FILE=.env.live to run the live one from the same folder.
ENV_FILE = PROJECT_ROOT / os.environ.get("APP_ENV_FILE", ".env")
if "APP_ENV_FILE" in os.environ and not ENV_FILE.is_file():
    raise RuntimeError(f"APP_ENV_FILE points to a file that does not exist: {ENV_FILE}")

_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore",
                                  hide_input_in_errors=True)

    # --- application
    app_name: str = "CrawPay"
    app_env: Literal["development", "testing", "production"] = "development"
    app_debug: bool = False  # only checked in production (must be false); use LOG_LEVEL for verbosity
    app_url: str = "http://localhost:8000"
    # Comma-separated Host header values the app answers to (Host-header attack defence).
    allowed_hosts: str = "localhost,127.0.0.1"

    # --- paths
    assets_dir: Path = PROJECT_ROOT / "public" / "assets"

    # --- logging
    log_level: str = "INFO"
    log_to_file: bool = False  # development convenience; in the cloud log to stdout and let the platform collect it
    log_path: Path = Path("storage/logs")  # relative paths are resolved against the project root

    # --- database (runtime user: should have NO schema-changing privileges in production)
    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_database: str
    db_username: str
    db_password: SecretStr = SecretStr("")
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_connect_timeout: int = 5   # seconds to open a connection
    db_read_timeout: int = 30     # seconds to wait for a query result

    # Optional separate account for migrations (needs CREATE/ALTER). Falls back to the runtime user.
    db_migration_username: str | None = None
    db_migration_password: SecretStr | None = None

    # --- authentication
    csrf_key: SecretStr = SecretStr("")  # at least 32 random characters
    mfa_required: bool = True             # TOTP for Super Admin and Client Admin
    session_idle_minutes: int = 30
    session_platform_idle_minutes: int = 15
    session_absolute_hours: int = 8
    argon2_memory_kib: int = Field(65536, ge=19456)
    argon2_time_cost: int = Field(3, ge=2)
    argon2_parallelism: int = Field(4, ge=1)
    password_hash_concurrency: int = Field(4, ge=1)

    # --- email (setup links, recovery, deletion notices)
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_from: str = ""
    smtp_security: Literal["starttls", "ssl", "none"] = "starttls"
    support_email: str = ""  # where organizations send written requests

    # --- background work (recovery release, deletion start and erase)
    run_scheduler: bool = True

    # --- this deployment. Sandbox and live are two deployments that share nothing but the code.
    payment_environment: Literal["sandbox", "production"]  # no default on purpose
    live_app_url: str = ""  # sandbox only: where "Upgrade to live" sends an organization
    sandbox_app_url: str = ""  # live only: link to the separate sandbox deployment
    trust_cf_connecting_ip: bool = False  # true only when nothing but your Cloudflare Tunnel can reach the app

    # --- Safaricom (deployment-wide only)
    mpesa_callback_base_url: str = ""
    stk_production_enabled: bool = False  # live deployment only; turn on after the Phase 7 tests
    daraja_max_concurrent: int = Field(10, ge=1, le=100)

    # --- merchant webhooks
    webhook_allow_loopback: bool = False  # sandbox development only: allows http://127.0.0.1:<port>

    # ------------------------------------------------------------------ validators
    @field_validator("log_level", mode="before")
    @classmethod
    def _normalise_log_level(cls, value: object) -> str:
        level = str(value).strip().upper()
        if level not in _LOG_LEVELS:
            raise ValueError(f"LOG_LEVEL must be one of {', '.join(_LOG_LEVELS)}")
        return level

    @field_validator("allowed_hosts")
    @classmethod
    def _normalise_allowed_hosts(cls, value: str) -> str:
        hosts = [h.strip() for h in value.split(",") if h.strip()]
        if not hosts:
            raise ValueError("ALLOWED_HOSTS needs at least one host")
        return ",".join(hosts)

    @model_validator(mode="after")
    def _production_guard(self) -> Settings:
        for name, value in (("LIVE_APP_URL", self.live_app_url), ("SANDBOX_APP_URL", self.sandbox_app_url)):
            if value:
                url = urlsplit(value)
                local = url.hostname in {"localhost", "127.0.0.1", "::1"}
                if (not url.hostname or url.username or url.password or url.query or url.fragment
                        or not (url.scheme == "https" or (url.scheme == "http" and local))):
                    raise ValueError(f"{name} must be an HTTPS base URL (HTTP is allowed on localhost)")
        if self.webhook_allow_loopback and (self.is_production or self.payment_environment != "sandbox"):
            raise ValueError("WEBHOOK_ALLOW_LOOPBACK is for sandbox development only")
        if self.app_env != "production":
            return self
        problems: list[str] = []
        if self.app_debug:
            problems.append("APP_DEBUG must be false in production")
        if not self.app_url.startswith("https://"):
            problems.append("APP_URL must start with https:// in production")
        hosts = self.allowed_hosts_list
        if "*" in hosts or all(h in _LOCAL_HOSTS for h in hosts):
            problems.append("ALLOWED_HOSTS must list your real domain(s) in production, not * or localhost")
        if not self.db_password.get_secret_value():
            problems.append("DB_PASSWORD must be set in production")
        if len(self.csrf_key.get_secret_value()) < 32:
            problems.append("CSRF_KEY must be at least 32 characters in production")
        if not self.mfa_required:
            problems.append("MFA_REQUIRED must be true in production")
        if not self.smtp_host or not self.smtp_from or not self.support_email:
            problems.append("SMTP_HOST, SMTP_FROM and SUPPORT_EMAIL must be set in production")
        if self.smtp_security == "none":
            problems.append("SMTP_SECURITY must not be none in production")
        if problems:
            raise ValueError("; ".join(problems))
        return self

    # ------------------------------------------------------------------ derived values
    @property
    def allowed_hosts_list(self) -> list[str]:
        return [h for h in self.allowed_hosts.split(",") if h]

    @property
    def session_cookie_name(self) -> str:
        # Named per deployment: browsers do not separate cookies by port, so two local sites would collide.
        name = f"crawpay_{self.payment_environment}_session"
        return f"__Host-{name}" if self.is_production else name

    @property
    def log_dir(self) -> Path:
        return self.log_path if self.log_path.is_absolute() else PROJECT_ROOT / self.log_path

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def database_url(self) -> URL:
        return self._url(self.db_username, self.db_password.get_secret_value())

    @property
    def migration_database_url(self) -> URL:
        if self.db_migration_username:
            password = self.db_migration_password.get_secret_value() if self.db_migration_password else ""
            return self._url(self.db_migration_username, password)
        return self.database_url

    def _url(self, username: str, password: str) -> URL:
        # URL.create escapes special characters in the password for us.
        return URL.create(
            "mysql+pymysql",
            username=username,
            password=password,
            host=self.db_host,
            port=self.db_port,
            database=self.db_database,
            query={"charset": "utf8mb4"},
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()


def environment_mapping() -> dict[str, str]:
    """.env file values overlaid with real environment variables (env wins).

    Used for the dynamic ENCRYPTION_KEY_<n> variables, which Settings cannot declare.
    """
    values = {k: v for k, v in dotenv_values(ENV_FILE).items() if v is not None}
    values.update(os.environ)
    return values

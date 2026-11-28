"""Application settings, read from environment variables and the .env file."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import dotenv_values
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    app_name: str = "CrawPay"
    app_env: Literal["development", "testing", "production"] = "development"
    app_debug: bool = False
    app_url: str = "http://localhost:8000"

    db_host: str = "127.0.0.1"
    db_port: int = 3306
    db_database: str
    db_username: str
    db_password: SecretStr = SecretStr("")

    mpesa_callback_base_url: str = ""

    @property
    def database_url(self) -> URL:
        # URL.create escapes special characters in the password for us.
        return URL.create(
            "mysql+pymysql",
            username=self.db_username,
            password=self.db_password.get_secret_value(),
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

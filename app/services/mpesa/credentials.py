"""Stores and retrieves each organization's Daraja credentials.

Rules this class enforces:
  * Secrets are encrypted before they touch the database.
  * organization_id is always a parameter supplied by trusted server-side code
    (the authenticated user or merchant), never read from request input here.
  * get_for_daraja() is the ONLY method that returns plain secrets. Call it from
    the Daraja/STK service at the moment of the API call and nowhere else.
  * Dashboards use get_masked(), which never decrypts anything.
  * The service never commits. The caller (the route / unit of work) owns the
    transaction and calls session.commit() when the whole operation succeeded.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.security.encryption import EncryptionService, context

_DIGITS_5_10 = re.compile(r"\d{5,10}")


class CredentialsNotFoundError(Exception):
    """No active credentials for this organization and environment."""


class OrganizationCredentialService:
    ENVIRONMENTS = ("sandbox", "production")
    TRANSACTION_TYPES = ("CustomerBuyGoodsOnline", "CustomerPayBillOnline")

    def __init__(self, session: Session, encryption: EncryptionService) -> None:
        self._db = session
        self._enc = encryption

    # ------------------------------------------------------------------ write
    def save(
        self,
        organization_id: int,
        environment: str,
        shortcode: str,
        till_number: str,
        transaction_type: str,
        consumer_key: str,
        consumer_secret: str,
        passkey: str,
        created_by: int | None = None,
    ) -> None:
        """Create or replace the credentials for one organization and environment.
        Replace-only: there is no "edit one secret" path."""
        self._assert_environment(environment)
        if transaction_type not in self.TRANSACTION_TYPES:
            raise ValueError("Unsupported transaction type.")
        for label, value in (("shortcode", shortcode), ("till number", till_number)):
            if _DIGITS_5_10.fullmatch(value) is None:
                raise ValueError(f"Invalid {label}.")
        if not consumer_key or not consumer_secret or not passkey:
            raise ValueError("Consumer key, consumer secret and passkey are required.")

        params: dict[str, Any] = {
            "organization_id": organization_id,
            "environment": environment,
            "shortcode": shortcode,
            "till_number": till_number,
            "transaction_type": transaction_type,
            "consumer_key_enc": self._encrypt(organization_id, environment, "consumer_key", consumer_key),
            "consumer_secret_enc": self._encrypt(organization_id, environment, "consumer_secret", consumer_secret),
            "passkey_enc": self._encrypt(organization_id, environment, "passkey", passkey),
            "consumer_key_hint": consumer_key[-4:],
            "key_version": self._enc.current_version,
        }

        # Look up first, then UPDATE or INSERT: works the same on MySQL 8 and MariaDB.
        # If two requests create the same brand-new row at once, the unique key makes
        # the second one fail with a duplicate-key error and the caller can retry.
        existing_id = self._db.execute(
            text(
                "SELECT id FROM organization_credentials "
                "WHERE organization_id = :organization_id AND environment = :environment FOR UPDATE"
            ),
            {"organization_id": organization_id, "environment": environment},
        ).scalar()

        if existing_id is not None:
            params["id"] = existing_id
            self._db.execute(
                text(
                    "UPDATE organization_credentials "
                    "SET shortcode = :shortcode, till_number = :till_number, "
                    "    transaction_type = :transaction_type, "
                    "    consumer_key_enc = :consumer_key_enc, "
                    "    consumer_secret_enc = :consumer_secret_enc, "
                    "    passkey_enc = :passkey_enc, "
                    "    consumer_key_hint = :consumer_key_hint, "
                    "    key_version = :key_version, "
                    "    is_active = 1, rotated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id AND organization_id = :organization_id AND environment = :environment"
                ),
                params,
            )
        else:
            params["created_by"] = created_by
            self._db.execute(
                text(
                    "INSERT INTO organization_credentials "
                    "(organization_id, environment, shortcode, till_number, transaction_type, "
                    " consumer_key_enc, consumer_secret_enc, passkey_enc, consumer_key_hint, "
                    " key_version, is_active, created_by) "
                    "VALUES "
                    "(:organization_id, :environment, :shortcode, :till_number, :transaction_type, "
                    " :consumer_key_enc, :consumer_secret_enc, :passkey_enc, :consumer_key_hint, "
                    " :key_version, 1, :created_by)"
                ),
                params,
            )

        # A token issued for the old keys must not be reused.
        self._db.execute(
            text("DELETE FROM daraja_tokens WHERE organization_id = :o AND environment = :e"),
            {"o": organization_id, "e": environment},
        )

        # The route records the audit entry, in the same transaction. It never includes a secret.

    # ------------------------------------------------------------------- read
    def get_masked(self, organization_id: int, environment: str) -> dict[str, Any] | None:
        """Safe view for dashboards. No secret is decrypted or returned."""
        self._assert_environment(environment)
        row = self._db.execute(
            text(
                "SELECT environment, shortcode, till_number, transaction_type, consumer_key_hint, "
                "       is_active, rotated_at, updated_at "
                "FROM organization_credentials "
                "WHERE organization_id = :organization_id AND environment = :environment"
            ),
            {"organization_id": organization_id, "environment": environment},
        ).mappings().first()
        if row is None:
            return None

        masked = dict(row)
        masked["consumer_key"] = "****" + masked.pop("consumer_key_hint")
        return masked

    def get_for_daraja(self, organization_id: int, environment: str) -> dict[str, str]:
        """Plain credentials for a Daraja call. Do not log, cache or return the result."""
        self._assert_environment(environment)
        row = self._db.execute(
            text(
                "SELECT shortcode, till_number, transaction_type, "
                "       consumer_key_enc, consumer_secret_enc, passkey_enc "
                "FROM organization_credentials "
                "WHERE organization_id = :organization_id AND environment = :environment AND is_active = 1"
            ),
            {"organization_id": organization_id, "environment": environment},
        ).mappings().first()
        if row is None:
            raise CredentialsNotFoundError("No active M-Pesa credentials for this organization and environment.")

        return {
            "shortcode": row["shortcode"],
            "till_number": row["till_number"],
            "transaction_type": row["transaction_type"],
            "consumer_key": self._decrypt(organization_id, environment, "consumer_key", row["consumer_key_enc"]),
            "consumer_secret": self._decrypt(organization_id, environment, "consumer_secret", row["consumer_secret_enc"]),
            "passkey": self._decrypt(organization_id, environment, "passkey", row["passkey_enc"]),
        }

    # --------------------------------------------------------------- rotation
    def rotate_encryption_keys(self, batch_size: int = 100) -> int:
        """Re-encrypt rows still on an old key version with the current key.
        Call repeatedly (e.g. from a CLI task) until it returns 0. Returns rows done in this batch."""
        rows = self._db.execute(
            text(
                "SELECT id, organization_id, environment, "
                "       consumer_key_enc, consumer_secret_enc, passkey_enc "
                "FROM organization_credentials "
                "WHERE key_version <> :current ORDER BY id LIMIT :limit FOR UPDATE"
            ),
            {"current": self._enc.current_version, "limit": max(1, int(batch_size))},
        ).mappings().all()

        for row in rows:
            org, env = int(row["organization_id"]), str(row["environment"])
            self._db.execute(
                text(
                    "UPDATE organization_credentials "
                    "SET consumer_key_enc = :ck, consumer_secret_enc = :cs, passkey_enc = :pk, "
                    "    key_version = :version, rotated_at = CURRENT_TIMESTAMP "
                    "WHERE id = :id"
                ),
                {
                    "ck": self._enc.reencrypt(row["consumer_key_enc"], context(org, env, "consumer_key")),
                    "cs": self._enc.reencrypt(row["consumer_secret_enc"], context(org, env, "consumer_secret")),
                    "pk": self._enc.reencrypt(row["passkey_enc"], context(org, env, "passkey")),
                    "version": self._enc.current_version,
                    "id": row["id"],
                },
            )
        return len(rows)

    # ---------------------------------------------------------------- helpers
    def _encrypt(self, organization_id: int, environment: str, field: str, value: str) -> str:
        return self._enc.encrypt(value, context(organization_id, environment, field))

    def _decrypt(self, organization_id: int, environment: str, field: str, payload: str) -> str:
        return self._enc.decrypt(payload, context(organization_id, environment, field))

    def _assert_environment(self, environment: str) -> None:
        if environment not in self.ENVIRONMENTS:
            raise ValueError("Invalid environment.")

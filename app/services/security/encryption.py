"""Reversible encryption for secrets that must be stored in the database
(Daraja consumer key/secret, passkey, webhook signing secrets).

Design (identical to the PHP version, so existing stored values stay readable):
  * XChaCha20-Poly1305 (authenticated encryption, libsodium via PyNaCl).
    Tampering with a stored value makes decryption fail.
  * A fresh random 24-byte nonce for every encryption.
  * Every value is bound to a "context" (organization + environment + field)
    through the AEAD additional data. A ciphertext copied to another
    organization or field refuses to decrypt.
  * Keys are versioned; the version is stored inside each payload, so old values
    stay readable while new writes use the current key.

Payload format:  v<version>:<base64(nonce + ciphertext)>
Key format (.env):  base64:<base64 of 32 random bytes>

Generate a key:  python -m app.services.security.encryption
"""
from __future__ import annotations

import base64
import binascii
import os
import re
import secrets
from collections.abc import Mapping

from nacl import bindings
from nacl.exceptions import CryptoError

KEY_BYTES = bindings.crypto_aead_xchacha20poly1305_ietf_KEYBYTES      # 32
NONCE_BYTES = bindings.crypto_aead_xchacha20poly1305_ietf_NPUBBYTES   # 24
TAG_BYTES = bindings.crypto_aead_xchacha20poly1305_ietf_ABYTES        # 16

_PAYLOAD = re.compile(r"v(\d+):([A-Za-z0-9+/]+={0,2})")
_NAME = re.compile(r"[a-z0-9_]+")
_KEY_VAR = re.compile(r"ENCRYPTION_KEY_(\d+)")


class EncryptionError(Exception):
    """Any encryption, decryption or key-configuration failure.

    Messages are deliberately generic: they must never contain plaintext,
    ciphertext, keys or contexts, because exceptions end up in logs.
    """


def generate_key() -> str:
    """A new key string to paste into .env."""
    return "base64:" + base64.b64encode(secrets.token_bytes(KEY_BYTES)).decode("ascii")


def context(organization_id: int, environment: str, field: str) -> str:
    """Binds a ciphertext to its owner. organization_id must come from trusted server-side state."""
    if (
        not isinstance(organization_id, int)
        or isinstance(organization_id, bool)
        or organization_id < 1
        or _NAME.fullmatch(environment) is None
        or _NAME.fullmatch(field) is None
    ):
        raise EncryptionError("Invalid encryption context.")
    return f"org={organization_id};env={environment};field={field}"


def user_context(user_id: int, field: str) -> str:
    """Like context(), for secrets owned by a user rather than an organization."""
    if not isinstance(user_id, int) or isinstance(user_id, bool) or user_id < 1 or _NAME.fullmatch(field) is None:
        raise EncryptionError("Invalid encryption context.")
    return f"user={user_id};field={field}"


def _decode_key(encoded: str) -> bytes:
    if not encoded.startswith("base64:"):
        raise EncryptionError('Encryption keys must start with "base64:".')
    try:
        raw = base64.b64decode(encoded[7:], validate=True)
    except (binascii.Error, ValueError):
        raise EncryptionError("Encryption key must be 32 random bytes, base64 encoded.") from None
    if len(raw) != KEY_BYTES:
        raise EncryptionError("Encryption key must be 32 random bytes, base64 encoded.")
    return raw


class EncryptionService:
    def __init__(self, encoded_keys: Mapping[int, str], current_version: int) -> None:
        """encoded_keys: version -> "base64:..." key string. current_version encrypts all new values."""
        if not encoded_keys:
            raise EncryptionError("No encryption keys are configured.")

        self._keys: dict[int, bytes] = {}
        for version, encoded in encoded_keys.items():
            if not isinstance(version, int) or version < 1:
                raise EncryptionError("Encryption key versions must be positive integers.")
            self._keys[version] = _decode_key(str(encoded))

        if current_version not in self._keys:
            raise EncryptionError("The current encryption key version has no key configured.")
        self._current = current_version

    @classmethod
    def from_environment(cls, env: Mapping[str, str] | None = None) -> EncryptionService:
        """Reads ENCRYPTION_CURRENT_VERSION and ENCRYPTION_KEY_<n> (defaults to os.environ)."""
        env = os.environ if env is None else env

        keys: dict[int, str] = {}
        for name, value in env.items():
            match = _KEY_VAR.fullmatch(name)
            if match and isinstance(value, str):
                keys[int(match.group(1))] = value

        current = env.get("ENCRYPTION_CURRENT_VERSION")
        if not isinstance(current, str) or not current.isascii() or not current.isdigit():
            raise EncryptionError("ENCRYPTION_CURRENT_VERSION is missing or invalid.")
        return cls(keys, int(current))

    @property
    def current_version(self) -> int:
        return self._current

    def encrypt(self, plaintext: str, ctx: str) -> str:
        if plaintext == "":
            raise EncryptionError("Refusing to encrypt an empty value.")
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = bindings.crypto_aead_xchacha20poly1305_ietf_encrypt(
            plaintext.encode("utf-8"), ctx.encode("utf-8"), nonce, self._keys[self._current]
        )
        return f"v{self._current}:" + base64.b64encode(nonce + ciphertext).decode("ascii")

    def decrypt(self, payload: str, ctx: str) -> str:
        version, raw = self._parse(payload)
        if len(raw) < NONCE_BYTES + TAG_BYTES:
            raise EncryptionError("Stored value is malformed.")
        nonce, ciphertext = raw[:NONCE_BYTES], raw[NONCE_BYTES:]
        try:
            plaintext = bindings.crypto_aead_xchacha20poly1305_ietf_decrypt(
                ciphertext, ctx.encode("utf-8"), nonce, self._keys[version]
            )
        except CryptoError:
            # Wrong key, wrong context or modified data: deliberately not distinguished.
            raise EncryptionError("Decryption failed.") from None
        return plaintext.decode("utf-8")

    def version_of(self, payload: str) -> int:
        return self._parse(payload)[0]

    def needs_rotation(self, payload: str) -> bool:
        return self.version_of(payload) != self._current

    def reencrypt(self, payload: str, ctx: str) -> str:
        """Decrypt with the payload's own key version, encrypt again with the current one."""
        return self.encrypt(self.decrypt(payload, ctx), ctx)

    def _parse(self, payload: str) -> tuple[int, bytes]:
        match = _PAYLOAD.fullmatch(payload) if isinstance(payload, str) else None
        if match is None:
            raise EncryptionError("Stored value is malformed.")
        version = int(match.group(1))
        if version not in self._keys:
            raise EncryptionError("Stored value uses an unknown key version.")
        try:
            raw = base64.b64decode(match.group(2), validate=True)
        except (binascii.Error, ValueError):
            raise EncryptionError("Stored value is malformed.") from None
        return version, raw


if __name__ == "__main__":
    print(generate_key())

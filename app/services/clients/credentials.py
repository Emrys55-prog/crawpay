"""API key IDs and secrets.

A secret is 256 random bits, so a fast hash is enough: there is nothing to guess, unlike a password.
Only the SHA-256 of a secret is ever stored.
"""
from __future__ import annotations

import hashlib
import re
import secrets

_LABEL = {"sandbox": "test", "production": "live"}
KEY_ID = re.compile(r"mk_(test|live)_[0-9a-f]{32}")
# Compared against when no client matches, so a missing key does the same work as a wrong secret.
NO_SECRET = "0" * 64


def new_key_id(environment: str) -> str:
    return f"mk_{_LABEL[environment]}_{secrets.token_hex(16)}"


def new_secret(environment: str) -> str:
    return f"sk_{_LABEL[environment]}_{secrets.token_urlsafe(32)}"


def secret_hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def matches(secret: str, current: str, previous: str | None) -> bool:
    """`previous` is the old hash while its overlap lasts, otherwise None."""
    supplied = secret_hash(secret).encode()
    is_current = secrets.compare_digest(supplied, current.encode())
    is_previous = secrets.compare_digest(supplied, (previous or NO_SECRET).encode())
    return is_current or (previous is not None and is_previous)

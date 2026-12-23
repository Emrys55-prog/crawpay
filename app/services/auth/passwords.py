"""Password policy (NIST SP 800-63B-4) and Argon2id hashing (OWASP)."""
from __future__ import annotations

import re
import secrets
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path

from pwdlib import PasswordHash
from pwdlib.exceptions import UnknownHashError
from pwdlib.hashers.argon2 import Argon2Hasher

from app.core.config import Settings
from app.core.errors import AppError

MIN_LENGTH, MAX_LENGTH = 15, 128
_BLOCKLIST = frozenset((Path(__file__).with_name("blocklist.txt")).read_text("utf-8").splitlines())


def _normalise(password: str) -> str:
    return unicodedata.normalize("NFC", password)


def check_policy(password: str, *context: str) -> None:
    """context: words tied to this account (email, name, organization, product)."""
    password = _normalise(password)
    problem = None
    folded = password.casefold()
    rest = folded
    for value in ("crawpay", "mpesa", *context):
        for word in re.split(r"[^\w]+", value.casefold()):
            if len(word) >= 3:
                rest = rest.replace(word, "")
    if len(password) < MIN_LENGTH:
        problem = f"Use at least {MIN_LENGTH} characters."
    elif len(password) > MAX_LENGTH:
        problem = f"Use at most {MAX_LENGTH} characters."
    elif folded in _BLOCKLIST or len(set(folded)) < 5 or re.fullmatch(r"(.{1,8}?)\1+", folded):
        problem = "This password is too common or too repetitive."
    elif len(re.sub(r"[\W\d_]", "", rest)) < 4 and len(rest) < 8:
        problem = "This password relies too much on your name, email or the product name."
    if problem:
        raise AppError(422, "WEAK_PASSWORD", problem)


class PasswordService:
    def __init__(self, memory_kib: int, time_cost: int, parallelism: int, concurrency: int) -> None:
        self._hasher = PasswordHash((Argon2Hasher(time_cost=time_cost, memory_cost=memory_kib, parallelism=parallelism),))
        # Argon2 is memory hungry: cap how many run at once.
        self._slots = threading.BoundedSemaphore(concurrency)
        self._dummy = self.hash(secrets.token_urlsafe(32))

    def hash(self, password: str) -> str:
        with self._slots:
            return self._hasher.hash(_normalise(password))

    def verify(self, password: str, stored: str | None) -> tuple[bool, str | None]:
        """(matches, new_hash_if_settings_changed). A missing hash costs the same time as a wrong password."""
        if len(password) > MAX_LENGTH:
            password, stored = "x", None
        with self._slots:
            try:
                ok, new = self._hasher.verify_and_update(_normalise(password), stored or self._dummy)
            except UnknownHashError:
                ok, new = self._hasher.verify_and_update("x", self._dummy)[0] and False, None
        return (ok and stored is not None), (new if stored else None)


@lru_cache
def _cached(memory_kib: int, time_cost: int, parallelism: int, concurrency: int) -> PasswordService:
    return PasswordService(memory_kib, time_cost, parallelism, concurrency)


def password_service(s: Settings) -> PasswordService:
    return _cached(s.argon2_memory_kib, s.argon2_time_cost, s.argon2_parallelism, s.password_hash_concurrency)

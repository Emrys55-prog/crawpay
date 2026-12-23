import pytest

from app.core.errors import AppError
from app.services.auth.passwords import PasswordService, check_policy


@pytest.mark.parametrize("pw", ["short", "a" * 14, "password" * 20, "aaaaaaaaaaaaaaaaaaaa", "x" * 129,
                                "Ada Lovelace 123", "iloveyouiloveyou"])
def test_weak_passwords_are_rejected(pw):
    with pytest.raises(AppError) as e:
        check_policy(pw, "ada@example.com", "Ada Lovelace")
    assert e.value.code == "WEAK_PASSWORD"


def test_long_passphrases_with_spaces_are_accepted():
    check_policy("purple tractor sings quietly at noon", "ada@example.com", "Ada")


def test_hash_is_argon2id_and_verifies():
    s = PasswordService(19456, 2, 1, 2)
    h = s.hash("purple tractor sings quietly")
    assert h.startswith("$argon2id$")
    assert s.verify("purple tractor sings quietly", h)[0] is True
    assert s.verify("purple tractor sings quietly!", h)[0] is False


def test_unicode_forms_are_treated_alike():
    s = PasswordService(19456, 2, 1, 2)
    h = s.hash("caf\u00e9 au lait on sunday")          # composed
    assert s.verify("cafe\u0301 au lait on sunday", h)[0]  # decomposed


def test_missing_hash_never_matches_but_still_costs_time():
    s = PasswordService(19456, 2, 1, 2)
    assert s.verify("anything at all here", None) == (False, None)


def test_old_settings_trigger_a_rehash():
    old = PasswordService(19456, 2, 1, 2).hash("purple tractor sings quietly")
    ok, new = PasswordService(24576, 2, 1, 2).verify("purple tractor sings quietly", old)
    assert ok and new and new != old

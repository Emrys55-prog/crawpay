"""Run:  pytest tests/unit"""
import base64

import pytest

from app.services.security.encryption import EncryptionError, EncryptionService, context, generate_key

KEY1 = generate_key()
KEY2 = generate_key()
CTX = context(1, "production", "consumer_secret")


def test_round_trip_returns_the_original_value():
    svc = EncryptionService({1: KEY1}, 1)
    payload = svc.encrypt("my-secret-value", CTX)
    assert svc.decrypt(payload, CTX) == "my-secret-value"
    assert payload.startswith("v1:")


def test_same_value_twice_gives_different_ciphertexts():
    svc = EncryptionService({1: KEY1}, 1)
    assert svc.encrypt("same", CTX) != svc.encrypt("same", CTX)


def test_ciphertext_does_not_contain_the_plaintext():
    svc = EncryptionService({1: KEY1}, 1)
    assert "visible-secret" not in svc.encrypt("visible-secret", CTX)


@pytest.mark.parametrize(
    "other",
    [
        context(2, "production", "consumer_secret"),  # another organization
        context(1, "production", "passkey"),          # another field
        context(1, "sandbox", "consumer_secret"),     # another environment
    ],
)
def test_wrong_context_cannot_decrypt(other):
    svc = EncryptionService({1: KEY1}, 1)
    payload = svc.encrypt("secret", CTX)
    with pytest.raises(EncryptionError):
        svc.decrypt(payload, other)


def test_tampered_ciphertext_is_rejected():
    svc = EncryptionService({1: KEY1}, 1)
    prefix, b64 = svc.encrypt("secret", CTX).split(":", 1)
    raw = bytearray(base64.b64decode(b64))
    raw[-1] ^= 0x01  # flip one bit
    with pytest.raises(EncryptionError):
        svc.decrypt(prefix + ":" + base64.b64encode(bytes(raw)).decode(), CTX)


@pytest.mark.parametrize("bad", ["not-a-payload", "v1:AAAA", "v1:!!!!", "", "v9:AAAA"])
def test_garbage_input_is_rejected(bad):
    svc = EncryptionService({1: KEY1}, 1)
    with pytest.raises(EncryptionError):
        svc.decrypt(bad, CTX)


def test_empty_values_are_refused():
    with pytest.raises(EncryptionError):
        EncryptionService({1: KEY1}, 1).encrypt("", CTX)


def test_unicode_round_trip():
    svc = EncryptionService({1: KEY1}, 1)
    assert svc.decrypt(svc.encrypt("päss-ключ-🔑", CTX), CTX) == "päss-ключ-🔑"


def test_key_rotation_old_values_stay_readable_and_reencrypt():
    payload_v1 = EncryptionService({1: KEY1}, 1).encrypt("rotate-me", CTX)

    new = EncryptionService({1: KEY1, 2: KEY2}, 2)
    assert new.decrypt(payload_v1, CTX) == "rotate-me"
    assert new.needs_rotation(payload_v1)

    payload_v2 = new.reencrypt(payload_v1, CTX)
    assert payload_v2.startswith("v2:")
    assert not new.needs_rotation(payload_v2)
    assert new.decrypt(payload_v2, CTX) == "rotate-me"


def test_a_retired_key_makes_its_old_values_unreadable():
    payload_v1 = EncryptionService({1: KEY1}, 1).encrypt("secret", CTX)
    with pytest.raises(EncryptionError):
        EncryptionService({2: KEY2}, 2).decrypt(payload_v1, CTX)


@pytest.mark.parametrize(
    "keys, current",
    [
        ({}, 1),
        ({1: "base64:" + base64.b64encode(b"too-short").decode()}, 1),
        ({1: "plain-text-key"}, 1),
        ({1: KEY1}, 2),          # current version has no key
        ({0: KEY1}, 0),          # versions start at 1
    ],
)
def test_bad_key_configuration_is_rejected(keys, current):
    with pytest.raises(EncryptionError):
        EncryptionService(keys, current)


def test_from_environment_reads_versioned_keys():
    svc = EncryptionService.from_environment(
        {"ENCRYPTION_CURRENT_VERSION": "2", "ENCRYPTION_KEY_1": KEY1, "ENCRYPTION_KEY_2": KEY2}
    )
    assert svc.current_version == 2
    assert svc.decrypt(svc.encrypt("x", CTX), CTX) == "x"
    with pytest.raises(EncryptionError):
        EncryptionService.from_environment({"ENCRYPTION_KEY_1": KEY1})


@pytest.mark.parametrize("args", [(0, "sandbox", "passkey"), (1, "sand;box", "passkey"), (1, "sandbox", "Pass Key")])
def test_context_rejects_invalid_input(args):
    with pytest.raises(EncryptionError):
        context(*args)

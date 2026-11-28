"""Integration tests for OrganizationCredentialService against a REAL development database.
Creates throw-away organizations and deletes them afterwards.   Run:  pytest tests/feature"""
import json
import secrets

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.mpesa.credentials import CredentialsNotFoundError, OrganizationCredentialService
from app.services.security.encryption import EncryptionError, EncryptionService, generate_key

KEY1, KEY2 = generate_key(), generate_key()


def _new_org(db: Session, label: str, tag: str) -> int:
    result = db.execute(
        text("INSERT INTO organizations (name, contact_email) VALUES (:n, :e)"),
        {"n": f"__test_org_{label}_{tag}", "e": f"test-{label}-{tag}@example.invalid"},
    )
    db.commit()
    return int(result.lastrowid)


@pytest.fixture(scope="module")
def world(engine):
    tag = secrets.token_hex(4)
    db = Session(engine)
    org_a, org_b = _new_org(db, "A", tag), _new_org(db, "B", tag)
    svc = OrganizationCredentialService(db, EncryptionService({1: KEY1}, 1))
    yield db, svc, org_a, org_b, tag
    db.rollback()
    db.execute(text("DELETE FROM organization_credentials WHERE organization_id IN (:a, :b)"), {"a": org_a, "b": org_b})
    db.execute(text("DELETE FROM organizations WHERE id IN (:a, :b)"), {"a": org_a, "b": org_b})
    db.commit()
    db.close()


def _save_a(world, secret="secretA-value", key="keyA-ABCD1234", passkey="passkeyA-value", env="production"):
    db, svc, org_a, _, _ = world
    svc.save(org_a, env, "174379", "123456", "CustomerBuyGoodsOnline", key, secret, passkey)
    db.commit()


def _save_b(world):
    db, svc, _, org_b, _ = world
    svc.save(org_b, "production", "555555", "654321", "CustomerPayBillOnline", "keyB-WXYZ9876", "secretB-value", "passkeyB-value")
    db.commit()


def test_get_for_daraja_returns_the_original_credentials(world):
    _save_a(world)
    _, svc, org_a, _, _ = world
    c = svc.get_for_daraja(org_a, "production")
    assert c["consumer_key"] == "keyA-ABCD1234"
    assert c["consumer_secret"] == "secretA-value"
    assert c["passkey"] == "passkeyA-value"
    assert (c["shortcode"], c["till_number"]) == ("174379", "123456")
    assert c["transaction_type"] == "CustomerBuyGoodsOnline"


def test_secrets_are_not_stored_in_plain_text(world):
    _save_a(world)
    db, _, org_a, _, _ = world
    row = db.execute(text("SELECT * FROM organization_credentials WHERE organization_id = :o"), {"o": org_a}).mappings().first()
    everything = "|".join(str(v) for v in row.values())
    for plain in ("keyA-ABCD1234", "secretA-value", "passkeyA-value"):
        assert plain not in everything
    assert row["consumer_secret_enc"].startswith("v1:")


def test_get_masked_exposes_no_secrets(world):
    _save_a(world)
    _, svc, org_a, _, _ = world
    masked = svc.get_masked(org_a, "production")
    assert masked["consumer_key"] == "****1234"
    dump = json.dumps(masked, default=str)
    for plain in ("secretA-value", "passkeyA-value", "keyA-ABCD1234"):
        assert plain not in dump


def test_organization_without_credentials_gets_nothing(world):
    db, svc, _, _, tag = world
    org_c = _new_org(db, "C", tag)
    try:
        with pytest.raises(CredentialsNotFoundError):
            svc.get_for_daraja(org_c, "production")
        assert svc.get_masked(org_c, "production") is None
    finally:
        db.execute(text("DELETE FROM organizations WHERE id = :c"), {"c": org_c})
        db.commit()


def test_ciphertext_copied_into_another_organizations_row_will_not_decrypt(world):
    _save_a(world)
    _save_b(world)
    db, svc, org_a, org_b, _ = world
    a_secret = db.execute(text("SELECT consumer_secret_enc FROM organization_credentials WHERE organization_id = :o"), {"o": org_a}).scalar()
    b_secret = db.execute(text("SELECT consumer_secret_enc FROM organization_credentials WHERE organization_id = :o"), {"o": org_b}).scalar()
    set_b = text("UPDATE organization_credentials SET consumer_secret_enc = :v WHERE organization_id = :o")
    try:
        db.execute(set_b, {"v": a_secret, "o": org_b})
        db.commit()
        with pytest.raises(EncryptionError):
            svc.get_for_daraja(org_b, "production")
    finally:
        db.rollback()
        db.execute(set_b, {"v": b_secret, "o": org_b})
        db.commit()
    assert svc.get_for_daraja(org_b, "production")["consumer_secret"] == "secretB-value"


def test_saving_again_replaces_the_credentials(world):
    _save_a(world)
    _save_a(world, secret="secretA-new", key="keyA-NEW00009", passkey="passkeyA-new")
    db, svc, org_a, _, _ = world
    count = db.execute(
        text("SELECT COUNT(*) FROM organization_credentials WHERE organization_id = :o AND environment = 'production'"), {"o": org_a}
    ).scalar()
    assert count == 1
    assert svc.get_for_daraja(org_a, "production")["consumer_secret"] == "secretA-new"
    assert svc.get_masked(org_a, "production")["consumer_key"] == "****0009"


def test_sandbox_and_production_are_stored_separately(world):
    _save_a(world, secret="secretA-new", key="keyA-NEW00009", passkey="passkeyA-new")
    db, svc, org_a, _, _ = world
    svc.save(org_a, "sandbox", "174379", "174379", "CustomerPayBillOnline", "sbxkey-1111", "sbxsecret", "sbxpasskey")
    db.commit()
    assert svc.get_for_daraja(org_a, "sandbox")["consumer_secret"] == "sbxsecret"
    assert svc.get_for_daraja(org_a, "production")["consumer_secret"] == "secretA-new"


def test_inactive_credentials_are_not_returned(world):
    _save_b(world)
    db, svc, _, org_b, _ = world
    db.execute(text("UPDATE organization_credentials SET is_active = 0 WHERE organization_id = :o"), {"o": org_b})
    db.commit()
    try:
        with pytest.raises(CredentialsNotFoundError):
            svc.get_for_daraja(org_b, "production")
    finally:
        db.execute(text("UPDATE organization_credentials SET is_active = 1 WHERE organization_id = :o"), {"o": org_b})
        db.commit()


@pytest.mark.parametrize(
    "args",
    [
        ("staging", "174379", "123456", "CustomerBuyGoodsOnline", "k", "s", "p"),
        ("sandbox", "174379", "123456", "Bogus", "k", "s", "p"),
        ("sandbox", "abc", "123456", "CustomerBuyGoodsOnline", "k", "s", "p"),
        ("sandbox", "174379", "123456", "CustomerBuyGoodsOnline", "", "s", "p"),
    ],
)
def test_invalid_input_is_rejected(world, args):
    _, svc, org_a, _, _ = world
    with pytest.raises(ValueError):
        svc.save(org_a, *args)


def test_invalid_environment_is_rejected_on_read(world):
    _, svc, org_a, _, _ = world
    with pytest.raises(ValueError):
        svc.get_for_daraja(org_a, "staging")


def test_key_rotation_reencrypts_rows_and_everything_works_on_the_new_key(world):
    db, _, org_a, org_b, _ = world
    _save_a(world, secret="secretA-new", key="keyA-NEW00009", passkey="passkeyA-new")
    _save_a(world, env="sandbox", secret="sbxsecret", key="sbxkey-1111", passkey="sbxpasskey")
    _save_b(world)

    rotating = OrganizationCredentialService(db, EncryptionService({1: KEY1, 2: KEY2}, 2))
    total = 0
    while (n := rotating.rotate_encryption_keys(1)) > 0:
        total += n
        db.commit()
    db.commit()
    assert total >= 3

    old = db.execute(
        text("SELECT COUNT(*) FROM organization_credentials WHERE organization_id IN (:a, :b) AND key_version <> 2"),
        {"a": org_a, "b": org_b},
    ).scalar()
    assert old == 0

    # The old key can now be retired: a service holding ONLY key 2 reads everything.
    only_new = OrganizationCredentialService(db, EncryptionService({2: KEY2}, 2))
    assert only_new.get_for_daraja(org_a, "production")["consumer_secret"] == "secretA-new"
    assert only_new.get_for_daraja(org_b, "production")["passkey"] == "passkeyB-value"
    assert rotating.rotate_encryption_keys() == 0

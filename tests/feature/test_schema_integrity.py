"""Database integrity tests: proves the SCHEMA itself rejects cross-organization links,
invalid amounts, duplicates and mismatched role assignments, so these rules do not depend
on application code being bug-free.

Run against a DEVELOPMENT database only. Creates throw-away rows and removes them at the end.
Needs MySQL 8.0.16+ / MariaDB 10.2.1+ (older versions silently ignore CHECK constraints).
Run:  pytest tests/feature/test_schema_integrity.py
"""
import secrets
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError


# ------------------------------------------------------------------ helpers
def insert(conn, table: str, row: dict) -> int:
    cols = ", ".join(row)
    binds = ", ".join(f":{c}" for c in row)
    return int(conn.execute(text(f"INSERT INTO {table} ({cols}) VALUES ({binds})"), row).lastrowid)


def stk(conn, org, client, **override) -> int:
    row = {
        "organization_id": org, "client_id": client, "environment": "sandbox",
        "merchant_reference": "ORD-" + secrets.token_hex(3),
        "request_hash": secrets.token_hex(32),
        "phone": "254712345678", "amount": "100.00",
        "callback_token": secrets.token_hex(32),
    }
    return insert(conn, "stk_requests", {**row, **override})


def txn(conn, org, client, stk_id, **override) -> int:
    row = {
        "organization_id": org, "client_id": client, "stk_request_id": stk_id,
        "merchant_reference": "ORD-x", "phone": "254712345678", "amount": "100.00",
    }
    return insert(conn, "transactions", {**row, **override})


def callback(conn, org, stk_id) -> int:
    return insert(conn, "callbacks", {
        "organization_id": org, "stk_request_id": stk_id,
        "raw_payload": "{}", "payload_hash": "a" * 64,
    })


def webhook(conn, org, client) -> int:
    return insert(conn, "merchant_webhooks", {
        "organization_id": org, "client_id": client, "url": "https://example.invalid/hook",
        "signing_secret_enc": "v1:AAAA", "key_version": 1,
    })


def delivery(conn, org, client, webhook_id, txn_id, event="payment.succeeded") -> int:
    return insert(conn, "webhook_deliveries", {
        "organization_id": org, "client_id": client, "webhook_id": webhook_id,
        "transaction_id": txn_id, "event": event, "payload": "{}",
    })


def user_role(conn, user, role, scope) -> None:
    conn.execute(
        text("INSERT INTO user_roles (user_id, role_id, scope_key) VALUES (:u, :r, :s)"),
        {"u": user, "r": role, "s": scope},
    )


def assert_rejected(needles, fn) -> None:
    """The database must reject the statement, and the error must name one of `needles`."""
    with pytest.raises(DBAPIError) as exc:
        fn()
    message = str(exc.value)
    assert any(n in message for n in needles), f"rejected, but not by the expected rule: {message[:220]}"


# ----------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def w(engine):
    """A small world: two organizations, clients, users, roles and one valid payment chain."""
    conn = engine.connect().execution_options(isolation_level="AUTOCOMMIT")  # each statement commits, like PDO
    tag = secrets.token_hex(4)
    w = SimpleNamespace(conn=conn, tag=tag, orgs=[], users=[], roles=[])

    w.org_a = insert(conn, "organizations", {"name": f"__t_orgA_{tag}", "contact_email": f"a-{tag}@example.invalid"})
    w.org_b = insert(conn, "organizations", {"name": f"__t_orgB_{tag}", "contact_email": f"b-{tag}@example.invalid"})
    w.orgs = [w.org_a, w.org_b]

    def mk_client(org, n):
        return insert(conn, "clients", {
            "organization_id": org, "name": n + tag, "api_key_id": f"k-{n}-{tag}", "api_secret_hash": "x",
        })

    w.client_a1, w.client_a2, w.client_b1 = mk_client(w.org_a, "A1"), mk_client(w.org_a, "A2"), mk_client(w.org_b, "B1")

    def mk_user(org, n):
        row = {"name": n, "email": f"{n}-{tag}@example.invalid", "password_hash": "x"}
        if org is not None:
            row["organization_id"] = org
        return insert(conn, "users", row)

    w.user_a, w.user_b, w.user_p = mk_user(w.org_a, "ua"), mk_user(w.org_b, "ub"), mk_user(None, "up")
    w.users = [w.user_a, w.user_b, w.user_p]

    w.role_a = insert(conn, "roles", {"organization_id": w.org_a, "name": f"RoleA {tag}"})
    w.role_b = insert(conn, "roles", {"organization_id": w.org_b, "name": f"RoleB {tag}"})
    w.role_p = insert(conn, "roles", {"name": f"RoleP {tag}"})  # platform role (organization_id NULL)
    w.roles = [w.role_a, w.role_b, w.role_p]

    yield w

    ids = lambda xs: ",".join(str(int(x)) for x in xs) or "0"
    orgs, users, roles = ids(w.orgs), ids(w.users), ids(w.roles)
    for sql in (
        f"DELETE FROM webhook_deliveries WHERE organization_id IN ({orgs})",
        f"DELETE FROM merchant_webhooks WHERE organization_id IN ({orgs})",
        f"DELETE FROM callbacks WHERE organization_id IN ({orgs}) OR (organization_id IS NULL AND payload_hash = '{'a' * 64}' AND raw_payload = '{{}}')",
        f"DELETE FROM transactions WHERE organization_id IN ({orgs})",
        f"DELETE FROM stk_requests WHERE organization_id IN ({orgs})",
        f"DELETE FROM sessions WHERE user_id IN ({users})",
        f"DELETE FROM user_roles WHERE user_id IN ({users})",
        f"DELETE FROM users WHERE id IN ({users})",
        f"DELETE FROM roles WHERE id IN ({roles})",
        f"DELETE FROM clients WHERE organization_id IN ({orgs})",
        f"DELETE FROM organizations WHERE id IN ({orgs})",
    ):
        try:
            conn.execute(text(sql))
        except DBAPIError as exc:
            print("cleanup warning:", str(exc)[:160])
    try:
        conn.execute(text("DELETE FROM login_attempts WHERE email LIKE :p"), {"p": f"%-{tag}@example.invalid"})
    except DBAPIError as exc:
        print("cleanup warning:", str(exc)[:160])
    conn.close()


@pytest.fixture(scope="module")
def chain(w):
    c = w.conn
    w.stk_a1 = stk(c, w.org_a, w.client_a1)
    w.txn_a1 = txn(c, w.org_a, w.client_a1, w.stk_a1)
    w.hook_a1 = webhook(c, w.org_a, w.client_a1)
    delivery(c, w.org_a, w.client_a1, w.hook_a1, w.txn_a1)

    w.stk_a2 = stk(c, w.org_a, w.client_a2)
    w.txn_a2 = txn(c, w.org_a, w.client_a2, w.stk_a2)
    w.hook_a2 = webhook(c, w.org_a, w.client_a2)
    return w


# ------------------------------------------- 1. a valid chain works
def test_valid_chain_works(chain):
    assert chain.stk_a1 and chain.txn_a1 and chain.hook_a1 and chain.hook_a2


# ------------------------------------- 2. cross-organization payment links
def test_stk_request_cannot_use_a_client_from_another_organization(chain):
    assert_rejected(["fk_stk_org_client"], lambda: stk(chain.conn, chain.org_a, chain.client_b1))


def test_transaction_cannot_use_a_client_from_another_organization(chain):
    c = chain.conn
    assert_rejected(["fk_txn_org_client"], lambda: txn(c, chain.org_a, chain.client_b1, stk(c, chain.org_a, chain.client_a1)))


def test_transaction_cannot_differ_from_the_client_of_the_stk_request(chain):
    c = chain.conn
    assert_rejected(["fk_txn_client_stk"], lambda: txn(c, chain.org_a, chain.client_a2, stk(c, chain.org_a, chain.client_a1)))


def test_transaction_cannot_attach_to_another_organizations_stk_request(chain):
    c = chain.conn
    assert_rejected(
        ["fk_txn_org_stk", "fk_txn_client_stk"],
        lambda: txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_b, chain.client_b1)),
    )


# ------------------------------------------------------------ 3. callbacks
def test_unmatched_callback_is_allowed(chain):
    callback(chain.conn, None, None)


def test_matched_callback_with_the_correct_organization_is_allowed(chain):
    callback(chain.conn, chain.org_a, chain.stk_a1)


def test_callback_cannot_be_matched_to_another_organizations_stk_request(chain):
    assert_rejected(["fk_callbacks_org_stk"], lambda: callback(chain.conn, chain.org_b, chain.stk_a1))


def test_callback_with_only_an_organization_is_rejected(chain):
    assert_rejected(["chk_callbacks_matched_together"], lambda: callback(chain.conn, chain.org_a, None))


def test_callback_with_only_a_stk_request_is_rejected(chain):
    assert_rejected(["chk_callbacks_matched_together"], lambda: callback(chain.conn, None, chain.stk_a1))


# ------------------------------------------------------------- 4. webhooks
def test_webhook_cannot_be_created_for_another_organizations_client(chain):
    assert_rejected(["fk_webhooks_org_client"], lambda: webhook(chain.conn, chain.org_a, chain.client_b1))


def test_delivery_cannot_pair_a_webhook_with_a_different_clients_transaction(chain):
    assert_rejected(["fk_deliveries_client_txn"],
                    lambda: delivery(chain.conn, chain.org_a, chain.client_a1, chain.hook_a1, chain.txn_a2))


def test_delivery_cannot_use_a_different_clients_webhook(chain):
    assert_rejected(["fk_deliveries_client_webhook"],
                    lambda: delivery(chain.conn, chain.org_a, chain.client_a1, chain.hook_a2, chain.txn_a1, "payment.failed"))


def test_delivery_cannot_claim_another_organization_for_a_client(chain):
    assert_rejected(["fk_deliveries_org_client"],
                    lambda: delivery(chain.conn, chain.org_b, chain.client_a1, chain.hook_a1, chain.txn_a1, "payment.cancelled"))


def test_the_same_notification_cannot_be_recorded_twice(chain):
    assert_rejected(["uq_deliveries_unique_event"],
                    lambda: delivery(chain.conn, chain.org_a, chain.client_a1, chain.hook_a1, chain.txn_a1))


# ------------------------------------------------------ 5. user and role scope
def test_organization_user_with_role_of_the_same_organization(w):
    user_role(w.conn, w.user_a, w.role_a, w.org_a)


def test_other_organization_user_with_its_own_role(w):
    user_role(w.conn, w.user_b, w.role_b, w.org_b)


def test_platform_user_with_platform_role(w):
    user_role(w.conn, w.user_p, w.role_p, 0)


def test_organization_user_cannot_get_another_organizations_role_by_role_scope(w):
    assert_rejected(["fk_user_roles_role"], lambda: user_role(w.conn, w.user_a, w.role_b, w.org_a))


def test_organization_user_cannot_get_another_organizations_role_by_user_scope(w):
    assert_rejected(["fk_user_roles_user"], lambda: user_role(w.conn, w.user_a, w.role_b, w.org_b))


def test_organization_user_cannot_get_a_platform_role(w):
    assert_rejected(["fk_user_roles_role"], lambda: user_role(w.conn, w.user_b, w.role_p, w.org_b))


def test_organization_user_cannot_get_a_platform_role_claiming_platform_scope(w):
    assert_rejected(["fk_user_roles_user"], lambda: user_role(w.conn, w.user_b, w.role_p, 0))


def test_platform_user_cannot_get_an_organization_role(w):
    assert_rejected(["fk_user_roles_role"], lambda: user_role(w.conn, w.user_p, w.role_a, 0))


def test_two_platform_roles_cannot_share_a_name(w):
    assert_rejected(["uq_roles_scope_name"], lambda: insert(w.conn, "roles", {"name": f"RoleP {w.tag}"}))


# ------------------------------------------------ 6. amounts and phone format
def test_stk_amount_of_zero_is_rejected(chain):
    assert_rejected(["chk_stk_amount_positive"], lambda: stk(chain.conn, chain.org_a, chain.client_a1, amount="0.00"))


def test_stk_negative_amount_is_rejected(chain):
    assert_rejected(["chk_stk_amount_positive"], lambda: stk(chain.conn, chain.org_a, chain.client_a1, amount="-5.00"))


def test_transaction_amount_of_zero_is_rejected(chain):
    c = chain.conn
    assert_rejected(["chk_txn_amount_positive"],
                    lambda: txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_a, chain.client_a1), amount="0.00"))


def test_phone_not_in_254_format_is_rejected(chain):
    assert_rejected(["chk_stk_phone_format"], lambda: stk(chain.conn, chain.org_a, chain.client_a1, phone="0712345678"))


def test_phone_numbers_starting_2547_and_2541_are_accepted(chain):
    stk(chain.conn, chain.org_a, chain.client_a1, phone="254712345678")
    stk(chain.conn, chain.org_a, chain.client_a1, phone="254112345678")


# ---------------------------------------------------- 7. duplicate protection
def test_idempotency_key_rules(chain):
    c, key = chain.conn, "idem-" + chain.tag
    stk(c, chain.org_a, chain.client_a1, idempotency_key=key)                       # first: accepted
    assert_rejected(["uq_stk_client_idempotency"],                                    # same client: rejected
                    lambda: stk(c, chain.org_a, chain.client_a1, idempotency_key=key))
    stk(c, chain.org_a, chain.client_a2, idempotency_key=key)                       # other client: allowed


def test_many_stk_requests_may_have_no_checkout_id_yet(chain):
    stk(chain.conn, chain.org_a, chain.client_a1)
    stk(chain.conn, chain.org_a, chain.client_a1)


def test_duplicate_checkout_request_id_is_rejected(chain):
    c, cid = chain.conn, "ws_CO_" + chain.tag
    stk(c, chain.org_a, chain.client_a1, checkout_request_id=cid)
    assert_rejected(["uq_stk_checkout_request_id"], lambda: stk(c, chain.org_a, chain.client_a1, checkout_request_id=cid))


def test_duplicate_callback_token_is_rejected(chain):
    c, token = chain.conn, secrets.token_hex(32)
    stk(c, chain.org_a, chain.client_a1, callback_token=token)
    assert_rejected(["uq_stk_callback_token"], lambda: stk(c, chain.org_a, chain.client_a1, callback_token=token))


def test_second_transaction_for_the_same_stk_request_is_rejected(chain):
    assert_rejected(["uq_transactions_stk_request"], lambda: txn(chain.conn, chain.org_a, chain.client_a1, chain.stk_a1))


def test_transactions_without_a_receipt_number_can_repeat(chain):
    c = chain.conn
    txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_a, chain.client_a1))
    txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_a, chain.client_a1))


def test_duplicate_safaricom_receipt_number_is_rejected(chain):
    c, receipt = chain.conn, "R" + secrets.token_hex(4).upper()
    txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_a, chain.client_a1), receipt_number=receipt)
    assert_rejected(["uq_transactions_receipt"],
                    lambda: txn(c, chain.org_a, chain.client_a1, stk(c, chain.org_a, chain.client_a1), receipt_number=receipt))


# ------------------------------------------------------ 8. deletion safety
def test_a_client_with_payments_cannot_be_deleted(chain):
    assert_rejected(["foreign key constraint fails"],
                    lambda: chain.conn.execute(text("DELETE FROM clients WHERE id = :i"), {"i": chain.client_a1}))


def test_an_organization_with_clients_cannot_be_deleted(chain):
    assert_rejected(["foreign key constraint fails"],
                    lambda: chain.conn.execute(text("DELETE FROM organizations WHERE id = :i"), {"i": chain.org_a}))


# ------------------------------------- 9. sessions and login attempts
def _session_row(user_id):
    from datetime import datetime, timedelta
    return {
        "id": secrets.token_hex(32), "user_id": user_id, "payload": "x",
        "expires_at": (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S"),
    }


def test_a_session_can_be_stored_for_a_user(w):
    insert(w.conn, "sessions", _session_row(w.user_a))


def test_a_session_cannot_belong_to_a_user_that_does_not_exist(w):
    assert_rejected(["fk_sessions_user"], lambda: insert(w.conn, "sessions", _session_row(999999999)))


def test_a_login_attempt_can_be_recorded(w):
    insert(w.conn, "login_attempts", {"email": f"ua-{w.tag}@example.invalid", "ip_address": "203.0.113.7"})

# Phase 8: merchant webhooks (install and test)

Design: save the Claude doc "MPESA APP — Phase 8 design: merchant webhooks" as `PHASE8_1.md` beside this file.

## Install (against commit 078e3c8)

Back up the database first.

```bash
git apply --check phase8.patch && git apply phase8.patch
pip install -r requirements-dev.txt
alembic upgrade head        # revision 0007
pytest                      # expect 394 passed
```

If your runtime database user has per-table rights, grant it SELECT, INSERT, UPDATE, DELETE on `webhook_attempts`.

## Run

Beside the web app and the payment worker, run a third process (one set per deployment):

```bash
python -m scripts.webhook_worker
```

## Test on your laptop (sandbox, APP_ENV=development)

1. Add `WEBHOOK_ALLOW_LOOPBACK=true` to `.env`.
2. You need a sandbox client's key ID (`ck_test_...`, not the secret).
3. `python -m scripts.webhook_setup ck_test_... http://127.0.0.1:9000/webhook` and copy the secret.
4. Terminal A: `python -m scripts.webhook_receiver whsec_...`
5. Terminal B: `python -m scripts.webhook_worker`
6. Terminal C:
   - `python -m scripts.webhook_setup ck_test_... --test` prints `OK` in A.
   - `python -m scripts.simulate_payment ck_test_...` (also `--outcome failed`, `cancelled`, `late`).
7. Wrong secret: restart A with another value; it says `REJECTED`.
8. Retries: restart A with `--mode 500` (or stop it), simulate a payment, then restart it normally and run
   `python -m scripts.webhook_retry_now`.
9. Try `--mode slow` (timed out), `redirect` (not followed) and `410` (webhook turned off; set the address again).
10. Set the setting back to `false` when you finish.

This does not prove public DNS, a real certificate or Safaricom's callback. Test those after a tunnel.

## API

Organization users (`/api/v1/clients/{id}/webhook`): `GET`, `PUT {url}`, `POST /disable`, `/enable`,
`/rotate-secret {keep_old_secret}`, `/revoke-old-secret`, `/test`, `GET /deliveries`, `GET /deliveries/{id}`,
`POST /deliveries/{id}/resend`. Reading needs `clients.view`, changing needs `clients.update`; setting the
address, enabling and rotating also need a fresh password and an authenticator.

Merchant API key, read only: `GET /api/v1/merchant/webhook/deliveries` and `/{id}`.

## What your site receives

Headers `webhook-id`, `webhook-timestamp`, `webhook-signature` (Standard Webhooks). `verify()` in
`scripts/webhook_receiver.py` shows the check.

```json
{"type": "payment.succeeded", "timestamp": "2026-12-29T07:07:24Z",
 "data": {"environment": "sandbox", "request_id": 1, "merchant_reference": "ORD-1",
          "account_reference": "Payment", "amount": 10, "phone": "254712***678", "status": "SUCCESS",
          "reason": "PAID", "result_code": 0, "receipt_number": "ABC123", "created_at": "2026-12-29T06:57:23Z"}}
```

Answer 2xx within 15 seconds. Ignore a repeated `webhook-id`. Let a success replace a failure, never the reverse.

## Behaviour to know

- Turning a webhook off ends what was waiting; those can be resent after turning it on.
- One event of each type per payment. A timeout later confirmed as another kind of failure sends nothing new.
- A receipt that arrives after the success event is not sent again; read it from the API.
- Tested on MariaDB 10.11 only.

## Left for later

Privacy notice (24-hour old-secret overlap) and network egress rules: Phase 10. Dashboard pages: Phase 9.

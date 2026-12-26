# Phase 6.2: STK Push, install and test

## Install (Windows, C:\MPESA APP)
1. Back up the database.
2. Copy the files from the zip over your Phase 5 folder (or `git apply phase6.patch`).
3. `pip install -r requirements-dev.txt`
4. `alembic upgrade head`   (revision 0005)
5. Add to `.env`:
       MPESA_CALLBACK_BASE_URL=https://your-test-subdomain
       STK_PRODUCTION_ENABLED=false
       DARAJA_MAX_CONCURRENT=10
   Add the same subdomain to ALLOWED_HOSTS. Then restart the app.
6. `python -m pytest`   (299 passed when written, on MariaDB 10.11; MySQL not run)

## Routes (HTTP Basic: merchant key ID and secret, over HTTPS)
    POST /api/v1/merchant/stk/push              header Idempotency-Key (8-100 of A-Z a-z 0-9 . _ -)
    GET  /api/v1/merchant/stk/requests/{id}

Body: phone, amount (whole shillings), merchant_reference, optional account_reference and description.

## Sandbox push (PowerShell)
    $auth = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("mk_test_...:sk_test_..."))
    curl.exe -i https://your-test-subdomain/api/v1/merchant/stk/push `
      -H "Authorization: Basic $auth" -H "Idempotency-Key: test-0001" `
      -H "Content-Type: application/json" `
      -d '{\"phone\":\"07XXXXXXXX\",\"amount\":1,\"merchant_reference\":\"TEST1\"}'

## Beyond the design
* The HTTP library is `httpx2` (already used by the tests), not `httpx`.
* `stk_requests.response_code` is widened to 20 characters; 10 cut Daraja's error codes short.
* Extra answers: 403 live payments off, 503 callback address or encryption not set, 503 server busy.
* Not built (Phase 7): callback receiver, STK Query. Until then callbacks get 404.

## Unconfirmed until the sandbox test
Daraja's error codes and messages come from third-party guides.

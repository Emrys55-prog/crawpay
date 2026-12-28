# Phase 7.2: install and test

## 1. Apply (Git Bash, C:\MPESA APP, clean working tree)
    git apply --check phase7.patch && git apply phase7.patch
Back up the database, then:
    alembic upgrade head          # revision 0006, no new packages

## 2. Sandbox deployment (your current .env). Add these first; PAYMENT_ENVIRONMENT is required:
    PAYMENT_ENVIRONMENT=sandbox
    LIVE_APP_URL=https://YOUR-LIVE-SUBDOMAIN
    TRUST_CF_CONNECTING_IP=true     # only if the app is reachable through the tunnel alone
    MPESA_CALLBACK_BASE_URL=https://YOUR-SANDBOX-SUBDOMAIN
    python -m pytest                # development database only; expect 345 passed

If your database already holds production clients or credentials, the app refuses to start and names the table.

## 3. Live deployment
New database and database user (load database/mpesa_app_schema.sql, then the seeder). Copy .env to .env.live
and change (check every one is present): PAYMENT_ENVIRONMENT=production, DB_DATABASE, DB_USERNAME, DB_PASSWORD, CSRF_KEY,
ENCRYPTION_KEY_1 (generate new ones), APP_URL, ALLOWED_HOSTS, MPESA_CALLBACK_BASE_URL, LIVE_APP_URL empty,
STK_PRODUCTION_ENABLED=false, LOG_PATH=storage/logs-live.
    export APP_ENV_FILE=.env.live
    alembic upgrade head
    python -m scripts.create_super_admin

## 4. Run: two processes per deployment
    uvicorn app.main:app --port 8000                              # sandbox web
    python -m scripts.payment_worker                              # sandbox worker
    APP_ENV_FILE=.env.live uvicorn app.main:app --port 8001       # live web
    APP_ENV_FILE=.env.live python -m scripts.payment_worker       # live worker
Point each tunnel hostname at its own port. Without a worker nothing is ever marked paid.
Variables set in the shell override the env file, so do not export settings globally.

## 5. Sandbox checks (also the Phase 6 push)
Send a push (PHASE6_2.md), then GET /api/v1/merchant/stk/requests/{id}:
 - enter the PIN: SUCCESS / PAID
 - cancel: CANCELLED / CANCELLED_BY_CUSTOMER
 - ignore it: NO_RESPONSE, then TIMEOUT (or whatever code the sandbox really sends: note it)
 - stop the web app before entering the PIN, start it again: the worker recovers it (no receipt)
Check the `callbacks` table and confirm the codes and payload match the design.
Only then set STK_PRODUCTION_ENABLED=true in .env.live and send KES 1.

## Live account requests
    GET  /upgrade   (sandbox)  -> /go-live (live form)
    GET  /api/v1/platform/live-requests
    POST /api/v1/platform/live-requests/{id}/approve      (fresh password)
    POST /api/v1/platform/live-requests/{id}/reject  {"reason": "..."}
The form does not prove who is asking: check the organization yourself before approving.
For the privacy policy (Phase 10): pending and rejected requests are kept until you remove them.

# Phase 9: dashboards (install and test)

Design: save the Claude doc "MPESA APP — Phase 9 design: dashboards" as `PHASE9_1.md` beside this file.
All nine decisions are as recommended, and export and the audit log viewer are included.

## Install (against commit decc256)

Back up the database first.

```bash
git apply --check phase9.patch && git apply phase9.patch
pip install -r requirements-dev.txt      # adds segno
alembic upgrade head                     # revision 0008 (one index)
pytest                                   # expect 406 passed
```

Run the web app, the payment worker and the webhook worker as before, then open `http://localhost:8000/app`.
Everyone signs in again once (the cookie has a new name).

## Check by hand

1. As Super Admin: overview, organizations, requests. There is no payments, clients or audit page.
2. As Client Admin: create a client, set a webhook, send a test.
   For the local receiver set `WEBHOOK_ALLOW_LOOPBACK=true`, run `python -m scripts.webhook_receiver whsec_...`
   and `python -m scripts.webhook_worker`; set the setting back to `false` afterwards.
3. `python -m scripts.simulate_payment mk_test_...` then look at Payments, the detail page and Export CSV.
4. As a view-only user: no create, export or audit actions.
5. Idle warning: leave a tab alone. It warns in the last minute (29th minute, 14th for Super Admin).
6. Sign out in one tab; the others follow within a moment.

## What changed outside the dashboard

- `scripts/webhook_setup.py` is deleted; use the client's page.
- `POST /users` and `/users/{id}/setup-link` now email the link. In production they no longer return the token.
- The session cookie is `crawpay_<environment>_session`, SameSite=Strict, and ends with the browser.
- New routes: `/api/v1/transactions` (list, `/summary`, `/clients`, `/export`, `/{id}`, POST), `/api/v1/audit-log`,
  `/api/v1/platform/overview`, `/api/v1/auth/session-time`.

## Limits

- Export holds at most 10,000 payments; narrow the dates for more.
- The pages do not refresh themselves. Use Refresh.
- A real STK prompt from the dashboard is not tested: it needs Daraja credentials and a tunnel.
- Browser checks ran in Chromium only, on MariaDB.

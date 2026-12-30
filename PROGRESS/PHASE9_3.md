# Phase 9, part 3: routes for the fuller dashboard

Server only. Nothing in `public/assets` changes.

## Install (against commit 579872a)

```bash
git apply --check phase9-routes.patch && git apply phase9-routes.patch
alembic upgrade head      # revision 0009: worker_heartbeats
pytest                    # expect 411 passed
```

Restart the web app and both workers, or the health page shows them as stopped.

## Routes (all under /api/v1)

| Screen | Route | Permission |
| --- | --- | --- |
| Overview | `GET /reports/overview` | transactions.view |
| Takings | `GET /reports/takings?date_from&date_to&group=day\|month` | transactions.view |
| Takings export | `GET /reports/takings/export` (same query) | transactions.export, recent password |
| By client | `GET /reports/clients?date_from&date_to` | transactions.view |
| Failures | `GET /reports/failures?date_from&date_to` | transactions.view |
| Needs attention | `GET /transactions/attention` | transactions.view |
| Payment's webhooks | `GET /transactions/{id}/deliveries` | transactions.view_details and clients.view |
| Receipt | `GET /transactions/{id}/receipt` | transactions.view_details |
| Setup checklist | `GET /organization/setup` | organization.view |
| Signed-in devices | `GET /auth/sessions` | signed in |
| Sign out one / the rest | `DELETE /auth/sessions/{id}`, `POST /auth/sessions/revoke-others` | signed in |
| Platform growth | `GET /platform/growth` | organizations.view |
| Platform audit log | `GET /platform/audit-log?action&organization_id&date_from&date_to&page` | platform.audit_logs.view |
| System health | `GET /platform/health` | organizations.view |
| Help | `GET /auth/me` now includes `support_email` | signed in |

## Shapes worth knowing

- Reports default to the last 30 days, at most 366. Days are Nairobi days.
- `success_rate` is a percentage of finished payments, or `null` when none finished.
- Overview gives `today`, `last_7_days`, `last_30_days`, each with `previous`: the same length of time just before.
- Needs attention: pending payments that are unknown or older than 10 minutes (up to 100), and `failed_webhooks`.
- Health: each worker has `running` and `seconds_since_seen`. The `scheduler` runs inside the web app when
  `RUN_SCHEDULER=true`.

## No route needed

API guide, privacy, terms, help text and not-found pages are static. `/privacy` and `/terms` would still need
page shells in `app/api/pages.py`; they are not written.

## Not included

Filtering organizations by "setup complete".

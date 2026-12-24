# Phase 4: organization management

## Install

1. Back up the database.
2. Copy these files over your project and delete `scripts/dev_create_organization.py`.
3. `alembic upgrade head` (revision 0003). No new Python packages.
4. Add the new settings from `.env.example` to your `.env`: `SMTP_*`, `SUPPORT_EMAIL`, `RUN_SCHEDULER`.
5. `python -m pytest` on a DEVELOPMENT database. The new tests run the timed jobs, which act on anything due there.

**A public server must run with `APP_ENV=production`.** In any other mode the API returns setup tokens to
Super Admin. Production refuses to start without SMTP_HOST, SMTP_FROM and SUPPORT_EMAIL.

## Routes (under /api/v1)

| Who | Routes |
| --- | --- |
| Public | `POST /auth/recovery-request`, `POST /auth/recovery-confirm`, page `GET /link` |
| Super Admin | `GET, POST /platform/organizations`; `GET, PATCH /platform/organizations/{id}`; `POST .../suspend`, `/reactivate`, `/admin-invite` |
| Super Admin | `GET /platform/recovery-requests`, `POST .../{id}/approve` |
| Super Admin | `GET /platform/deletion-requests`, `POST .../{id}/confirm`, `/reject` |
| Organization | `GET, PATCH /organization`; `GET, PUT /organization/credentials/{environment}` |
| Client Admin | `GET, POST, DELETE /organization/deletion` (DELETE cancels or restores) |
| Client Admin | `GET /organization/recovery-requests`, `POST .../{id}/cancel` |

## Differences from the design document

- Notices have no one-click cancel link: an admin signs in and cancels.
- `GET /link` is new: a small page so emailed links work before the Phase 9 dashboard.
- Approving a recovery uses the `organizations.update` permission.
- The 30 days are counted from when deletion starts (1 hour after confirmation).
- An erased organization keeps its name, which therefore stays taken.

## Not built yet

- Purging retained payment records after the retention period.
- Phases 5 and 6 must refuse merchant requests unless the organization is `active`.
  Phases 7 and 8 must still process callbacks and webhooks for payments already started.

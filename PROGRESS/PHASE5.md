# Phase 5: merchant client management

## Install

1. Commit or stash your own changes, so you can see exactly what Phase 5 changes.
2. Back up the database.
3. Copy these files over your project.
4. `alembic upgrade head` (revision 0004). No new Python packages and no new `.env` settings.
5. `python -m pytest` on a DEVELOPMENT database (APP_ENV=development). Expect 253 passed.

## Routes (under /api/v1)

| Route | Permission | Fresh password |
| --- | --- | --- |
| `GET /clients`, `GET /clients/{id}` | clients.view | no |
| `POST /clients` | clients.create | yes |
| `PATCH /clients/{id}` | clients.update | no |
| `POST /clients/{id}/disable` | clients.update | no |
| `POST /clients/{id}/enable` | clients.update | yes |
| `POST /clients/{id}/rotate-secret` body `{"keep_old_secret": true}` | clients.revoke_credentials | yes |
| `POST /clients/{id}/revoke-old-secret` | clients.revoke_credentials | no |
| `GET /merchant/me` | API key ID and secret | - |

## For developers connecting a website

- Send the key ID as the username and the secret as the password (HTTP Basic), over https only.
- Keep the secret on your server. Never put it in browser code, a mobile app or Git.
- The secret is shown once. If you lose it, rotate it.
- After a rotation the old secret works for 24 hours. Update your site within that time.
- Only one old secret is kept. Rotating twice stops the oldest one immediately.
- If a secret leaked: rotate with `keep_old_secret: false`. If the leaked one is already the old one, use
  `revoke-old-secret`.

    curl -u "mk_test_...:sk_test_..." https://your-domain/api/v1/merchant/me

## Try it locally (Git Bash)

Start the app with `uvicorn app.main:app`, then use a Client Admin of your own organization:

    H='Sec-Fetch-Site: same-origin'; B=http://localhost:8000/api/v1
    curl -c jar -b jar -H "$H" -H 'Content-Type: application/json' $B/auth/login \
      -d '{"email":"YOU","password":"YOUR PASSWORD"}'

Copy `csrf_token` into `T=...`. If `mfa_pending` is true, send your 6-digit code and take the NEW token:

    curl -c jar -b jar -H "$H" -H "X-CSRF-Token: $T" -H 'Content-Type: application/json' \
      $B/auth/mfa/verify -d '{"code":"123456"}'

(First time: call `POST $B/auth/mfa/enrol` with the same headers and no body, and add the secret to your app.)

    curl -c jar -b jar -H "$H" -H "X-CSRF-Token: $T" -H 'Content-Type: application/json' \
      $B/clients -d '{"name":"My shop","environment":"sandbox"}'

Delete the `jar` file afterwards: it holds your session.

## Deployment notes

- Production refuses merchant requests that did not arrive over https. Behind a proxy, uvicorn believes the
  `X-Forwarded-Proto` header only from `--forwarded-allow-ips` (default `127.0.0.1`).
- With a Cloudflare Tunnel on the same machine, point it at `http://127.0.0.1:8000`, not `localhost`, which
  may connect over `::1` and be refused. On a cloud host, set `--forwarded-allow-ips` to your proxy's address.
- If every visitor appears to have the same IP address, that setting is wrong.

## Differences from the design document

- Correct credentials are never rate limited. Only wrong ones get 429 (more than 20 in 15 minutes from one
  address), so nobody can lock a merchant out.
- `keep_old_secret` must be stated on every rotation.
- Failed merchant logins are written to the log and counted, not added to the organization's audit trail.

## Also fixed

`test_every_route_is_protected_unless_explicitly_public` was not checking any `/api/v1` route: this FastAPI
version nests them inside included routers. It now walks them all and fails if it finds none.

## Not built yet

- Webhook settings (Phase 8). Limits on valid payment requests (Phase 6).
- The privacy notice and the Super Admin document (Phase 10).

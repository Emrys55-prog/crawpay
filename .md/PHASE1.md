# Phase 1 — Application foundation (FastAPI)

## What exists, and the test that proves it

| Piece | Where | Proof |
| --- | --- | --- |
| Settings from `.env` (validated, production guard) | `app/core/config.py` | `tests/unit/test_config.py` |
| Database engine, per-request session, timeouts | `app/db/session.py` | `tests/feature/test_health_db.py` |
| Routing (`/health`, `/health/db`) | `app/api/health.py` | `tests/unit/test_errors_and_middleware.py` |
| One JSON error format, no leaked internals | `app/core/errors.py` | same file |
| Request ID, safe access log, last-resort 500 | `app/core/middleware.py` | same file |
| Security headers, Host-header check | `app/core/middleware.py`, `app/factory.py` | same file |
| Logging with secret/phone redaction | `app/core/logging_setup.py` | `tests/unit/test_logging.py` |
| Static files + favicon | `app/core/static.py` | `tests/unit/test_static.py` |
| Encryption layer | `app/services/security/encryption.py` | `tests/unit/test_encryption.py` |
| Migrations baseline (Alembic) | `alembic.ini`, `database/alembic/` | `tests/unit/test_migrations.py` |

## Decisions (change them on purpose, not by accident)

1. **Sync SQLAlchemy.** Routes are plain `def`; FastAPI runs them in a threadpool. Switching to async later means rewriting the services.
2. **Services never commit.** The route is the unit of work and calls `session.commit()`.
3. **Versions are pinned exactly.** FastAPI is pre-1.0 and has broken things in minor releases. Upgrade deliberately, then run all tests.
4. **Error format:** `{"success": false, "message": ..., "error": {"code", "request_id", "details"?}}`. Validation errors never echo input values.
5. **Logs never contain** query strings, raw callback paths (only the route template), SQL parameters, or unredacted secrets/phones. Console always; a daily file only when `LOG_TO_FILE=true` (no size rotation: it breaks on Windows with `--reload`). In production log to stdout.
6. **No `debug=True`** and no docs in production.
7. **Alembic baseline = empty revision `0001`.** Your schema was imported from `database/mpesa_app_schema.sql`; `alembic stamp 0001` records that. Autogenerate is off until ORM models exist, so write migrations by hand, one schema change per revision (MySQL cannot roll back DDL). `alembic_version` becomes a 17th table. Optional `DB_MIGRATION_USERNAME` lets migrations use a stronger account than the runtime app.

## Run and verify

    pip install -r requirements-dev.txt
    pytest -rs                                   # expect everything passed, nothing skipped
    alembic stamp 0001 && alembic current        # once per database
    uvicorn app.main:app --reload --no-server-header
    # then open /health, /health/db, /assets/site.webmanifest, /favicon.ico

Behind Cloudflare Tunnel on the same machine add `--proxy-headers`. Do NOT make security decisions
(rate limits, allow-lists) from `X-Forwarded-For` yet: a client can prepend fake values to it.

## Phase 1 is done when
- [ ] `pytest -rs`: all pass, 0 skipped
- [ ] `/health/db` returns ok; stop MySQL and it returns a clean 503 (no details)
- [ ] `alembic current` shows `0001 (head)`
- [ ] manifest and favicon load from `/assets` and `/favicon.ico`
- [ ] `git status` shows no `.env`, no log files
- [ ] you can explain each decision above in your own words

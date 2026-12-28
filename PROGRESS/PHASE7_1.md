# Phase 7.1: callbacks and transaction processing, design

## Decisions
1. Sandbox and live are two deployments of one codebase. Each has its own subdomain, env file, database,
   database user, encryption key, CSRF key, callback address and worker.
2. SUCCESS only after STK Query confirms it. The receipt comes from the callback.
3. 1037: PENDING while querying; TIMEOUT after 10 minutes; a confirmed late success still wins.
4. Callback source address is recorded, never used to refuse.
5. The query worker is its own process.
6. No answer after 24 hours: PENDING / UNCONFIRMED, never guessed as failed.
7. Going live: the organization registers afresh on the live site; Super Admin accepts the request.

## How a payment settles
Callback -> stored in `callbacks` -> applied. A success only queues a query. The worker queries at 1, 2, 5
and 10 minutes, then hourly until 24 hours.

| Code | Status / reason |
| --- | --- |
| 0 (query) | SUCCESS / PAID |
| 1 | FAILED / INSUFFICIENT_FUNDS |
| 1032 | CANCELLED / CANCELLED_BY_CUSTOMER |
| 2001 | FAILED / WRONG_PIN |
| 1019 | TIMEOUT / EXPIRED |
| 1037 | PENDING, later TIMEOUT / NO_RESPONSE |
| 1001 | PENDING / CUSTOMER_BUSY |
| 1025, 9999 | PENDING / PROMPT_ERROR |
| 4999, errors, 429 | no change |
| anything else | PENDING / UNRECOGNISED_CODE |

Also: AMOUNT_MISMATCH, RECEIPT_CONFLICT, UNCONFIRMED, NOT_SENT, REFUSED.
A failure callback is applied without a query. It is ignored if a success was already claimed.

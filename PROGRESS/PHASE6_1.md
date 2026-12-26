# Phase 6.1: STK Push, design

All eight decisions agreed. Based on commit 92603ed (Phase 5). What was built is in PHASE6_2.md.

## Scope
**In:** a merchant asks for a payment, MPESA APP sends the STK Push with that organization's own Daraja
credentials, stores what happened, and lets the merchant read it back.
**Out:** callbacks and STK Query (Phase 7), merchant webhooks (Phase 8), dashboards (Phase 9).

## Research: what Daraja expects
From developer guides and client libraries, not Safaricom's own pages. Confirm in the sandbox.
- OAuth token valid about an hour. A new one cancels the previous one for that Daraja app.
- `POST /mpesa/stkpush/v1/processrequest`; password is base64(shortcode + passkey + `YYYYMMDDHHmmss`).
- Amount 1 to 250,000 whole shillings; AccountReference up to 12; TransactionDesc up to 13.
- "Accepted" does not mean the customer paid.
- Avoid `mpesa`, `safaricom`, `sql`, `query`, `exec` in the callback URL.
- For a till: BusinessShortCode is the store/head office number, PartyB the till, `CustomerBuyGoodsOnline`.
- A phone with a prompt open cannot get a second one.
- `500.001.1001` is described differently by different sources.

Sources: https://tailoredhosting.co.ke/guides/daraja-invalid-access-token ,
https://www.codecapsules.io/blog/mpesa-daraja-api-stk-push-nodejs/ ,
https://www.codewithkarani.com/blog/mpesa-1001-transaction-in-progress-retry

## API
- `POST /api/v1/merchant/stk/push`
- `GET /api/v1/merchant/stk/requests/{id}` (this client's only)

Body: `phone`, `amount`, `merchant_reference` (up to 100), optional `account_reference` (letters and digits,
up to 12) and `description` (up to 13). Organization, client, environment and callback URL never come from
the body. `Idempotency-Key`: 8 to 100 of `A-Z a-z 0-9 . _ -`, case-sensitive, used for good.

| Outcome | HTTP | Request | Transaction |
| --- | --- | --- | --- |
| Accepted | 202 | ACCEPTED | PENDING |
| Clear refusal | 502 | FAILED | FAILED |
| Never sent | 502 | FAILED | FAILED |
| Unclear (timeout, dropped connection, other 5xx) | 202 | UNKNOWN | PENDING |
| Bad input | 422 | none | none |
| Missing or malformed key | 400 | none | none |
| No credentials | 409 | none | none |
| Key reused for a different request | 422 | unchanged | unchanged |
| First call still sending | 409 | unchanged | unchanged |
| Over a limit | 429 | none | none |

## Flow
1. Authenticate and validate.
2. One short transaction: lock the organization, check the key, credentials and limits, save the request
   (INITIATED) and its transaction (PENDING).
3. Get a token and send, with no transaction open on the request.
4. Save the answer.

A push is never retried, except once after a rejected token. INITIATED older than two minutes reads as UNKNOWN.
An UNKNOWN request has no CheckoutRequestID, so only its callback can settle it.

## Security
Fixed Daraja hosts, certificate checks on, no redirects. Token stored encrypted, one per organization and
environment, refreshed under a row lock. Callback token stored only as a hash. No secrets or full phone
numbers in logs. Super Admin has no route or permission here.

## Decisions
1. Call Daraja during the request; no queue.
2. Idempotency-Key required.
3. Transaction created when the request is received, then marked by what happens.
4. Production pushes off (`STK_PRODUCTION_ENABLED=false`) until Phase 7.
5. 60 a minute per client; one push per phone per organization per 60 s unless the earlier one FAILED.
6. Dashboard payments wait for Phase 9.
7. Daraja token encrypted in the database.
8. 400 missing key, 422 key reused, 409 still sending.

## Carried into Phase 7
| What happened | Code | Status |
| --- | --- | --- |
| Paid | 0 | SUCCESS |
| Insufficient funds | 1 | FAILED |
| Customer cancelled | 1032 | CANCELLED |
| No response / unreachable | 1037 | TIMEOUT, after STK Query |
| Wrong PIN | 2001 | FAILED |

A callback can arrive before the push reply is saved. Confirm success with STK Query.

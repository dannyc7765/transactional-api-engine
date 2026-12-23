# Transactional API Engine

[![API Engine Test Pipeline](https://github.com/dannyc7765/transactional-api-engine/actions/workflows/api-tests.yml/badge.svg)](https://github.com/dannyc7765/transactional-api-engine/actions/workflows/api-tests.yml)

A small purchase API in FastAPI and PostgreSQL. Users register with a password and a starting balance, log in for a bearer token, and buy products. A purchase charges the wallet, reduces stock and records the order in one transaction, under row locks, so concurrent requests cannot oversell stock or overdraw a wallet. A Docker Compose test suite checks this against the running API and the database on every push.

## Endpoints

| Method and path | Auth | Purpose |
|-----------------|------|---------|
| `POST /users` | none | Register: `username` (up to 100 characters), `email` (up to 255), `password` (8 to 128 characters), `initial_deposit` |
| `POST /auth/token` | none | Exchange `username` and `password` for a bearer token |
| `POST /api/v1/orders/purchase` | bearer token | Buy `quantity` (1 to 1000, default 1) of `product_id` |

Products are created directly in the database; there is no product API.

```http
POST /api/v1/orders/purchase
Authorization: Bearer <token>
Idempotency-Key: 7f3c9a2e-checkout-1
Content-Type: application/json

{"product_id": "sku-123", "quantity": 2}
```

```json
201 Created
{"order_id": "8a1f...", "product_id": "sku-123", "quantity": 2, "total_amount": "40.00", "status": "CONFIRMED"}
```

## How it works

**Authentication.** Passwords are stored as salted scrypt hashes. `POST /auth/token` returns an HS256 JWT whose `sub` is the user id and which expires after 15 minutes (`TOKEN_TTL_SECONDS`). The purchase endpoint charges the user named by the token's `sub`. It does not accept a `user_id` in the body, and an attempt to send one is rejected. Tokens signed with another algorithm (including `alg=none`), with the wrong secret, past their expiry, or without `sub` get `401`.

**Purchase.** One transaction: lock the user row, lock the product row (always in that order, so there is no deadlock), check stock and balance, debit `price x quantity`, reduce stock, insert the order. The price comes from the locked product row, never from the client. Rows are locked with `SELECT ... FOR NO KEY UPDATE`. The schema backs this up with `CHECK (wallet_balance >= 0)`, `CHECK (stock >= 0)`, `CHECK (price > 0)` and a foreign key from each order to its product.

**Idempotency.** Send an `Idempotency-Key` header (1 to 255 characters) to make a purchase safe to retry. The key is stored with the order and is unique per user. A retry with the same key and the same body returns the original order with `201` and charges nothing. The same key with a different product or quantity gets `422`. Concurrent retries are safe because one user's purchases already wait on that user's row lock, so a retry only runs after the original commits. The header is optional: a retry without one creates a new order.

**Rate limit.** At most 20 purchases per user per 10 seconds (`RATE_LIMIT_PURCHASES`, `RATE_LIMIT_WINDOW_SECONDS`), counted per authenticated user, not per IP. Over the limit returns `429` with `Retry-After`.

**Database failures.** If the database connection drops mid-request, Postgres rolls the transaction back and the API returns `503` with `Retry-After`. The dead connection is closed rather than reused.

## Status codes

`POST /api/v1/orders/purchase` checks in this order, and the first failure decides the response:

| Code | Meaning |
|------|---------|
| `401` | Missing, malformed, expired or forged bearer token |
| `429` | Purchase rate limit exceeded for this user (`Retry-After` set) |
| `422` | Invalid body (unknown field, missing `product_id`, quantity outside 1 to 1000, text that is not valid Unicode, a NUL character in `product_id`), an empty or over-long `Idempotency-Key`, or a key reused with a different body |
| `404` | The token's user, or the product, does not exist |
| `409` | Not enough stock for the requested quantity |
| `402` | Not enough money in the wallet for price x quantity |
| `201` | Order placed: wallet charged and stock reduced |
| `503` | Database connection lost mid-request; nothing was charged (`Retry-After` set) |

Insufficient funds is always `402`. `422` is kept for requests that fail validation. Nothing is charged for any response other than `201`. Other endpoints: `POST /users` returns `409` for a taken username or email and `422` for an over-long one, and `POST /auth/token` returns `401` for a wrong password or unknown user (the same response for both). Both return `422` for a NUL character in a username or email, which PostgreSQL cannot store, and for a username, email or password that is not valid Unicode.

Each entry in a validation error's `detail` list has `loc`, `msg` and `type`. The submitted value is left out, so a rejected password is never sent back.

## Tests

96 tests in three suites, selected by folder or marker (`pytest -m concurrency|functional|contract`):

* **Concurrency (14):** many simultaneous purchases against one product or one wallet: no overselling (including multi-unit orders), no overdraw (10 concurrent $30 purchases on a $100 wallet give exactly 3 orders and a $10 balance), exactly one buyer charged when eight users race for one item, and 10 concurrent retries with one idempotency key giving one charge, one order and one `order_id`. One fault test kills the API's database connection with `pg_terminate_backend` after the wallet has been debited and before commit, then checks the wallet, stock and orders rolled back and the retry succeeds.
* **Functional (73):** the purchase lifecycle, authentication (token issue, missing, malformed, expired, wrong-signature and `alg=none` tokens, and user A trying to spend user B's wallet), rate limiting, the status-code table above, request parsing, text that is not valid Unicode or that the database cannot store, and database constraints. Every state-changing test checks the database directly, not just the HTTP status, and every rejection test checks that nothing changed.
* **Contract (9):** request and response models reject unknown fields, wrong types and invalid enums, and the typed HTTP client raises its own errors on a dropped connection, a timeout and a response that does not match its model. These need no running services.

Each test creates its own users and products and deletes them afterwards. Run everything the same way CI does:

```bash
docker compose up --build --abort-on-container-exit --exit-code-from test-runner
```

CI also scans the full git history for secrets with gitleaks, and publishes an [Allure report](https://dannyc7765.github.io/transactional-api-engine/) from `main`.

Defects found in the API and the pipeline, with their fixes, are in [INCIDENTS.md](INCIDENTS.md).

## Known limitations

* **Single process only.** The rate limiter keeps its state in memory, so it is only correct with one worker. Scaling out needs a shared store such as Redis.
* **No limit on login attempts.** `POST /auth/token` is not rate-limited.
* **No token revocation or refresh.** A token stays valid until it expires.
* **Self-funded wallets.** `initial_deposit` is taken from the client at registration. There is no payment integration and no way to add money later.
* **Optional idempotency.** A client that retries without an `Idempotency-Key` can create a duplicate order.
* **No read or admin endpoints.** There is no way to list orders or products, or to create products, through the API.
* **Test secrets in `docker-compose.yml`.** The database password and `JWT_SECRET` there are for the test harness only; a deployment would load them from a secret store.

More open items are listed at the end of [INCIDENTS.md](INCIDENTS.md#open-items).

## How this was built

Built with Claude Code. I directed the requirements and reviewed the changes. See [AI-LOG.md](AI-LOG.md).

## License

MIT. See [LICENSE](LICENSE).

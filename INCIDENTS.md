# Incident Log

Post-mortems for failures hit while building and hardening this project: what broke, why, how it was fixed, and what now prevents it from happening again.

This log covers two kinds of defect: **system defects** (bugs in the API itself) and **CI defects** (failures of the pipeline that builds, tests and publishes it). Mistakes in local tooling, the developer environment or test code are not logged here; their fixes are in the commit history.

Each entry follows the same structure: **Trigger, Impact, Root Cause, Mitigation, Prevention**.

**Read these first.** [INC-001](#inc-001-concurrent-purchases-oversold-inventory) is the concurrency suite catching an oversell race it was built to find. [INC-004](#inc-004-order-endpoint-accepted-zero-and-negative-prices) and [INC-010](#inc-010-two-money-paths-one-trusting-a-client-supplied-price) show a fully green suite hiding a money-printing bug, and [INC-011](#inc-011-purchase-charged-whichever-user-the-request-body-named) shows authentication that was tested everywhere except on the endpoint that moved money.

**Severity scale:** Low = developer inconvenience. Medium = degraded API behavior or a pipeline step that blocks delivery. High = incorrect API behavior or a broken quality gate. Critical = financial or data-integrity impact.

## Summary

| ID | Title | Severity | Type | Status |
|----|-------|----------|------|--------|
| [INC-001](#inc-001-concurrent-purchases-oversold-inventory) | Concurrent purchases oversold inventory | **Critical** | System defect | Resolved |
| [INC-002](#inc-002-allure-report-deploy-failed-with-http-403) | Allure report deploy failed with HTTP 403 | Medium | CI defect | Resolved |
| [INC-003](#inc-003-github-pages-served-the-readme-instead-of-the-allure-report) | GitHub Pages served the README instead of the Allure report | Low | CI defect | Resolved |
| [INC-004](#inc-004-order-endpoint-accepted-zero-and-negative-prices) | Order endpoint accepted zero and negative prices | **Critical** | System defect + test gap | Resolved (residual risk closed in INC-010) |
| [INC-005](#inc-005-invalid-input-returned-http-500) | Invalid input returned HTTP 500 | High | System defect + test gap | Resolved |
| [INC-006](#inc-006-purchase-endpoint-never-charged-the-wallet) | Purchase endpoint never charged the wallet | High | System defect + test gap | Resolved |
| [INC-007](#inc-007-secret-scanner-flagged-expired-test-jwts-in-published-allure-data) | Secret scanner flagged expired test JWTs in published Allure data | Low | CI defect (secret in published report) | Resolved |
| [INC-008](#inc-008-ci-metadata-steps-failed-on-root-owned-test-results) | CI metadata steps failed on root-owned test results | Low | CI defect | Resolved |
| [INC-009](#inc-009-wallet-balances-were-floats-at-the-api-and-test-boundary) | Wallet balances were floats at the API and test boundary | Low | System defect | Resolved |
| [INC-010](#inc-010-two-money-paths-one-trusting-a-client-supplied-price) | Two money paths, one trusting a client-supplied price | **Critical** | System defect + test gap | Resolved |
| [INC-011](#inc-011-purchase-charged-whichever-user-the-request-body-named) | Purchase charged whichever user the request body named | **Critical** | System defect | Resolved |
| [INC-012](#inc-012-a-dropped-database-connection-returned-500-mid-purchase) | A dropped database connection returned 500 mid-purchase | Medium | System defect + test gap | Resolved |
| [INC-013](#inc-013-over-long-username-or-email-returned-500) | Over-long username or email returned 500 | Medium | System defect + test gap | Resolved |
| [INC-014](#inc-014-nul-character-returned-500-on-every-endpoint) | NUL character returned 500 on every endpoint | Medium | System defect + test gap | Resolved |
| [INC-015](#inc-015-invalid-unicode-returned-500-on-every-endpoint) | Invalid Unicode returned 500 on every endpoint | Medium | System defect + test gap | Resolved |

---

## INC-001: Concurrent purchases oversold inventory

- **Date:** 2026-10-05
- **Severity:** **Critical** (data integrity, financial exposure)
- **Type:** System defect
- **Status:** Resolved

**Trigger.** The concurrency suite, written to attack exactly this. `tests/concurrency/test_race_conditions.py::test_concurrent_purchases_prevent_overselling` (then under `tests/chaos/`) fires 10 simultaneous purchases at a product with `stock = 1`.

**Impact.** In the original run, more than one request returned `201 Created` and stock went below zero. In a real system that is double-selling and unbacked fulfillment.

**Root cause.** The endpoint did a plain `SELECT stock` followed by an `UPDATE` under PostgreSQL's default `READ COMMITTED` isolation. Nothing locked the row between the check and the write, so concurrent transactions all read `stock = 1` and all passed the check. Because the update is relative (`stock = stock - 1`), later updates applied on top of the already-committed value and drove it negative.

**Mitigation.** The read takes a row lock inside the same transaction as the write:

```python
cur.execute(
    "SELECT stock, price FROM products WHERE product_id = %s FOR UPDATE;",
    (request.product_id,),
)
```

Competing transactions wait for the lock, then see `stock = 0` and receive a clean `409 Conflict`. The schema also enforces `CHECK (stock >= 0)` in `init.sql`. That constraint alone would only have turned silent oversell into 500 errors for the losers. The lock is what makes the losing requests fail cleanly.

**Prevention.**

- The regression test asserts exactly one `201`, nine `409`s, and a final stock of 0.
- A serialized baseline test (`test_serialized_purchases_baseline`) asserts the same 201-then-409 sequence without concurrency, so a logic failure and a concurrency failure are distinguishable.

---

## INC-002: Allure report deploy failed with HTTP 403

- **Date:** 2026-10-08
- **Severity:** Medium
- **Type:** CI defect
- **Status:** Resolved

**Trigger.** A push to `main` with all 20 tests passing.

**Impact.** The test job was green but the report deploy failed, and `gh-pages` was never created. The live report link in the README had nothing to serve.

```text
remote: Permission to dannyc7765/transactional-api-engine.git denied to github-actions[bot].
fatal: unable to access 'https://github.com/dannyc7765/transactional-api-engine.git/': The requested URL returned error: 403
```

**Root cause.** The workflow's `GITHUB_TOKEN` did not have write access to repository contents, so the push to `gh-pages` was rejected.

**Mitigation.**

1. Granted write access in `.github/workflows/api-tests.yml`:

```yaml
permissions:
  contents: write
```

2. Replaced the third-party report action with the Allure CLI installed directly in the runner (Java 17 plus the release tarball), so report generation no longer depends on an opaque action. The final push to `gh-pages` still uses `peaceiris/actions-gh-pages`.

**Prevention.** The deploy step runs with `if: always()`, so a failing test run still publishes its report. The permission is currently granted to the whole workflow rather than the deploy job alone; narrowing it is in [Open items](#open-items).

---

## INC-003: GitHub Pages served the README instead of the Allure report

- **Date:** 2026-10-08
- **Severity:** Low
- **Type:** CI defect
- **Status:** Resolved

**Trigger.** Opening `https://dannyc7765.github.io/transactional-api-engine/` after the first successful deploy.

**Impact.** The page rendered the repository README as a plain page, not the interactive Allure dashboard.

**Root cause.** The Pages source was set to the `main` branch. GitHub built `main` (rendering the README) while the report lived on `gh-pages`.

**Mitigation.** Set the Pages source to branch `gh-pages`, folder `/ (root)`, in the repository settings. A `.nojekyll` marker is also present on `gh-pages` so Pages serves the files as-is. The deploy action writes one by default, so committing it by hand is redundant.

**Prevention.** After the first deploy of any Pages site, open the published URL and confirm it shows the report before linking it from the README.

---

## INC-004: Order endpoint accepted zero and negative prices

- **Date:** 2026-10-10
- **Severity:** **Critical** (financial integrity)
- **Type:** System defect + test gap
- **Status:** Resolved (residual risk closed in [INC-010](#inc-010-two-money-paths-one-trusting-a-client-supplied-price))

**Trigger.** Code review of `POST /orders` during a hardening pass, performed while the original 20-test suite was fully green.

**Evidence.** Regression tests were written first (commit `49b1a8d`) and run against the *unfixed* API (7 failed, 1 passed). `negative_price` and `zero_price` both returned `201 Created` where `422` was expected:

```text
FAILED test_order_rejects_invalid_amounts_and_never_changes_balance[negative_price] - assert 201 == 422
FAILED test_order_rejects_invalid_amounts_and_never_changes_balance[zero_price]     - assert 201 == 422
```

**Impact.**

- **Zero price:** free orders were accepted.
- **Negative price:** the order total becomes negative, so the `balance < total` funds check can never fail, and `balance - total` *increases* the wallet. Derived from the code path; the regression test asserts rejection and an unchanged balance.
- Orders with a negative `total_amount` were persisted, because the column had no constraint.

**Root cause.** Four layers:

1. **Trust boundary.** The price in the order came from the client.
2. **Weak input model.** `price: float` and `quantity: int` had no bounds, and IDs were typed `UUID | str` (an earlier workaround for a strict test client).
3. **Float money.** Balance arithmetic was done with Python floats in application code, while the database column is `NUMERIC(12,2)`.
4. **Test gap, and the real lesson.** The data factory only produced valid values (price 5 to 250, quantity 1 to 10), and no test sent a boundary or hostile value. 20 green tests measured the happy path and nothing else.

**Mitigation** (commit `67b5722`, "fix: validate order amounts, use Decimal money, pooled connections, map errors to proper status codes"):

- `OrderCreateRequest`: `price: Decimal = Field(gt=0, max_digits=12, decimal_places=2)`, `quantity: int = Field(gt=0, le=1000)`, `user_id: UUID`.
- Totals computed with `Decimal` and quantized to cents.
- The balance update is done in SQL (`wallet_balance = wallet_balance - %s`) under the existing `SELECT ... FOR UPDATE` row lock, not read, modified, and written back in Python.

**Regression tests** (`tests/functional/test_order_validation.py`): `test_order_rejects_invalid_amounts_and_never_changes_balance`, parametrized over negative price, zero price, zero quantity, and negative quantity. Each asserts the status code *and* that the database balance is unchanged.

**Prevention.**

- Every defect gets a failing test before the fix, and the commit history shows red then green.
- Boundary and hostile inputs are part of the standard test matrix for any money-moving endpoint.

**Residual risk.** `POST /orders` still accepted a client-supplied price, so any *positive* price was honored. [INC-010](#inc-010-two-money-paths-one-trusting-a-client-supplied-price) removed the endpoint; the price now always comes from the `products` table.

---

## INC-005: Invalid input returned HTTP 500

- **Date:** 2026-10-10
- **Severity:** High
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Same hardening pass as INC-004, probing classes of invalid input beyond price.

**Evidence.** Against the unfixed API, five cases returned `500 Internal Server Error` where a 4xx was the correct contract:

| Input | Expected | Actual |
|-------|----------|--------|
| `quantity = 0` | 422 | 500 |
| `quantity = -1` | 422 | 500 |
| Duplicate username | 409 | 500 |
| Purchase by unknown user | 404 | 500 |
| `user_id = "not-a-uuid"` | 422 | 500 |

**Impact.**

- Expected client errors were indistinguishable from server outages, which would inflate any error-rate alert.
- The purchase endpoint returned `str(exception)` as the response body, which exposes database internals (constraint and column names) to callers.
- Connection handling was inconsistent: two endpoints opened a fresh `psycopg2.connect()` per request and used `with conn:` (which commits or rolls back but does not close), relying on garbage collection to release connections. A third closed explicitly.

**Root cause.** The database constraints were acting as the validation layer, with no exception mapping on top of them. The `UUID | str` unions, added earlier to work around a strict test client, accepted arbitrary strings, so malformed IDs reached the driver and failed there.

**Mitigation** (same commit, `67b5722`):

- Strict models: plain `UUID` for IDs (reversing the earlier widening), bounded `quantity`, `Decimal` money (see INC-004).
- `UniqueViolation` mapped to `409`. Unknown user and product mapped to `404`.
- Raw exception text removed from responses.
- Per-request connections replaced by one `ThreadedConnectionPool` created in the app lifespan, accessed through a single `db_conn()` context manager that commits on success, rolls back on any error, and always returns the connection to the pool.

**Regression tests** (`tests/functional/test_order_validation.py`): `test_duplicate_username_returns_409`, `test_purchase_by_unknown_user_returns_404_and_keeps_stock`, `test_purchase_with_non_uuid_user_id_returns_422`, plus the zero and negative quantity cases from INC-004. The post-fix run is 28 passed.

**Prevention.**

- Negative-path tests assert the *specific* status code and that no state changed, not just "not 200".
- Error responses are part of the API contract and are tested as such.

---

## INC-006: Purchase endpoint never charged the wallet

- **Date:** 2026-10-11
- **Severity:** High
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Auditing the README's claims against the code. The README promised protection against "negative ledger states and duplicate deductions", but `POST /api/v1/orders/purchase` never touched the wallet.

**Evidence.** Regression tests were written first (commit `4a48d9e`) and run against the unfixed API: 3 failed, 1 passed.

```text
FAILED test_concurrent_purchases_by_different_users_charge_exactly_one - assert [100.0, 100.0, ...] == [90.0, 100.0, ...]
FAILED test_purchase_charges_wallet_and_decrements_stock              - assert 100.0 == 90.0
FAILED test_purchase_with_insufficient_funds_changes_nothing          - assert 201 == 400
================ 3 failed, 1 passed ================
```

The one pass was the control: `test_concurrent_orders_never_overdraw_wallet` against `POST /orders`. That endpoint's row lock was already correct, and this was the first test to prove it.

**Impact.** Any user, including one with a $5 wallet, could "buy" a $10 item for free. Balances never changed and there was no insufficient-funds path.

**Root cause.** The handler checked and decremented stock but never read or updated `users.wallet_balance`. The existing race test used a single user and only inspected stock, so it could not notice. The README's claims were broader than the tests behind them.

**Mitigation** (commit `ccff5a4`, "fix: purchase charges wallet atomically with stock decrement and order insert"). One transaction, in this order:

1. Lock the user row with `FOR UPDATE`, or `404` if the user is missing.
2. Lock the product row with `FOR UPDATE`, then `404` if missing, `409` if out of stock, `400` if the wallet cannot cover the price.
3. Debit the wallet, decrement stock, and insert the order. If any step fails, none of them happen.

Locks are always taken in the order user, then product, so concurrent requests cannot deadlock each other.

**Regression tests.**

- `tests/functional/test_purchase_wallet.py`: a purchase charges the wallet and decrements stock, and an underfunded purchase changes nothing.
- `tests/concurrency/test_wallet_concurrency.py::test_concurrent_purchases_by_different_users_charge_exactly_one`: 8 users race for 1 item, exactly one is charged, seven are not, and stock ends at 0.

Post-fix full run: 35 passed.

**Prevention.** Each documentation claim maps to a named test, and an unbacked claim gets a test or gets deleted (Rule 10). Purchase tests assert both the money and the stock.

---

## INC-007: Secret scanner flagged expired test JWTs in published Allure data

- **Date:** 2026-10-11
- **Severity:** Low
- **Type:** CI defect (secret in published report)
- **Status:** Resolved

**Trigger.** The first full-history secret scan of this repository with gitleaks.

**Impact.** 12 findings, all from the `jwt` rule, across two commits (`7018a15` and `0a37af5`, six each). Every one was in Allure report data and none in application code: four in `data/test-cases/*.json`, and two each in `data/behaviors.json`, `data/suites.json`, `data/packages.json`, and `data/timeline.json`.

**Root cause.** An early version of the expired-token test passed the generated token as a parametrize value, so the token became part of the test ID. Allure writes test names and parameters into its report JSON, and the CI deploy commits that report to `gh-pages`, so each deploy put tokens into git history.

**Triage.** The claims of every flagged token were decoded without printing the token itself:

```text
Commit  Sub  Expires (UTC)
7018a15 test 2026-10-08 19:40:49   (x6)
0a37af5 test 2026-10-08 19:25:42   (x6)
```

All 12 were the deliberately expired test tokens (`sub=test`, expiry in the past), signed with a throwaway default secret that no longer exists in the code. An expired token is rejected whatever its signature, and the API now requires `JWT_SECRET` from the environment, so none of these can authenticate.

**Mitigation.**

- History was not rewritten. There was no live credential, and rewriting would change the commit hashes this log cites.
- The token was already out of the test ID: the expired-token case had been moved into its own test that builds the token inside the test body, so new reports no longer carry it.
- Added `.gitleaks.toml`, which keeps the default rules and allowlists exactly one case: the `jwt` rule on those five Allure report data paths. A first version covering only `data/test-cases` still left 8 findings. Grouping the scan output by file found the other four paths, and the allowlist was widened to match.
- Added a CI job that scans the full history with gitleaks and `--redact`, so a new real secret fails the build.

**Prevention.** Anything a test framework derives from its inputs (test IDs, parameters, report data) is a published artifact. Never build those from credentials or tokens (Rule 11).

---

## INC-008: CI metadata steps failed on root-owned test results

- **Date:** 2026-10-11
- **Severity:** Low
- **Type:** CI defect
- **Status:** Resolved

**Trigger.** Adding Allure environment metadata and trend-history steps to the workflow (PR #3).

**Impact.** The `test` job went red even though all 35 tests passed, and the Pages deploy was skipped:

```text
allure-results/environment.properties: Permission denied
cp: cannot create directory 'allure-results/history': Permission denied
```

**Root cause.** The `allure-results` directory is written by the test-runner container as root through a bind mount, so the runner's own user could not write into it. An existing `chmod -R 777` workaround sat inside the later report-generation step, after the two new steps had already run.

**Triage.** The first suspicion was a flaky test. The step log ruled that out: "Run Test Suite via Docker Compose" was green, and only the two new steps failed.

**Mitigation.** Added a step directly after the test run, before any step that writes into the folder:

```yaml
- name: Take ownership of test results
  if: always()
  run: sudo chown -R "$(id -u):$(id -g)" allure-results
```

**Prevention.** File ownership is not assumed across a container boundary (Rule 12). The older `chmod -R 777` is now redundant and tracked in [Open items](#open-items).

---

## INC-009: Wallet balances were floats at the API and test boundary

- **Date:** 2026-10-12
- **Severity:** Low
- **Type:** System defect
- **Status:** Resolved

**Trigger.** A review of the repository before tagging a release. Order amounts were `Decimal` end to end, but user wallet balances were not.

**Impact.** No incorrect value was ever stored. `users.wallet_balance` is `NUMERIC(12, 2)`, and the balance check and debit run in SQL under `FOR UPDATE`, so the money logic was exact. The float was only at the edges:

- `UserCreateRequest.initial_deposit` and `UserResponse.wallet_balance` were `float`, and `POST /users` echoed the submitted float instead of the stored value.
- `DbClient.get_user_balance` converted the exact `NUMERIC` to `float`, so tests compared money as floats.
- The data factories generated deposits and prices with `pyfloat`.

**Root cause.** `Decimal` was adopted for order amounts and the migration stopped there. The user model, the test helper and the factories were never revisited.

**Fix.**

- `initial_deposit` and `wallet_balance` are `Decimal` with `ge=0, max_digits=12, decimal_places=2`.
- `create_user` returns the validated `Decimal` and no longer round-trips through `str(float)`.
- `get_user_balance` returns the `Decimal` psycopg2 already provides.
- Factories build two-decimal `Decimal` values, and money assertions compare against `Decimal("...")`.

**Contract change.** Pydantic serializes `Decimal` as a JSON string, so `wallet_balance` in the `POST /users` response is now `"100.00"` instead of `100.0`.

**Verification.** New test: 4 concurrent $0.10 orders on a $0.30 wallet. Exactly 3 succeed and the balance ends at exactly `Decimal("0.00")`. This passes before and after the change, because the database arithmetic was already exact. It guards against a future regression to float math or a float column. 36 of 36 tests pass.

**Lesson.** Finish a type migration across every layer that touches the value, including test helpers, or the old type survives where nobody is looking.

## INC-010: Two money paths, one trusting a client-supplied price

- **Date:** 2026-12-05
- **Severity:** Critical
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Found in a separate AI code review (Claude, in chat), not by me and not by the tests. The review looked at the open item "client-supplied price on `POST /orders`".

**Impact.** Two endpoints moved money. `POST /orders` debited `price * quantity` with `price` taken from the request body, so any caller could buy anything for $0.01. `POST /api/v1/orders/purchase` used the server-side price but had no `quantity`, and because `PurchaseRequest` ignored unknown fields, a client that sent `quantity: 3` (or a `price`) got a `201` for one unit at list price with no error.

**Root cause.** The purchase endpoint was hardened (INC-001, INC-006) while the older order endpoint kept its client-priced design. Strict contracts (`extra="forbid"`) were applied to the order models only. Several tests also shared the one product seeded in `init.sql` and reset its stock between runs.

**Fix.**

- `POST /orders` and `OrderCreateRequest` are removed. There were no external callers, so the breaking change was free.
- The purchase endpoint takes `quantity` (1 to 1000, default 1), checks `stock >= quantity` (`409`) and `balance >= price * quantity` (`400`, now `402`) under the existing user -> product row locks, and records the real quantity and total.
- `PurchaseRequest` uses `extra="forbid"`, so an unknown field is a `422`.
- The schema enforces `CHECK (price > 0)` on `products` and a foreign key from `orders.item_id` to `products.product_id`, so the database itself rejects a free or negative-price product and an order for a product that does not exist.
- The purchase endpoint returns `order_id`, `product_id`, `quantity`, `total_amount` and `status` through a `PurchaseResponse` model.
- The `make_product` fixture creates a product with a chosen price and stock for each test and deletes it, with its orders, on teardown. The seeded product is gone from `init.sql`.

**Verification.** The wallet concurrency test now buys a seeded $30 product with 100 in stock: 10 concurrent purchases on a $100 wallet give exactly 3 `201`s, 7 `400`s, a `$10.00` balance and stock of 97. New tests cover multi-unit oversell under concurrency, invalid quantities, unknown fields (with a positive control), quantity above stock, the removed endpoint, the response body, and the price and foreign-key constraints, which are exercised directly against the database. The tests were committed first and 17 failed against the old code. A further test, for the removed endpoint, passed on the old code because it used an unknown user and got a 404 for that reason; it was rewritten to use a funded user, and then it failed with a 201. 48 of 48 tests pass.

**Lesson.** Two paths that move money are two attack surfaces. Hardening one does not harden the other.

## INC-011: Purchase charged whichever user the request body named

- **Date:** 2026-12-05
- **Severity:** Critical
- **Type:** System defect
- **Status:** Resolved

**Trigger.** Found in a separate AI code review (Claude, in chat), not by me and not by the tests. The review looked at authentication on the purchase endpoint.

**Impact.** `POST /api/v1/orders/purchase` took `user_id` from the request body and required no credentials. Anyone who knew or guessed a user id could spend that user's wallet. The only JWT check in the API guarded a demo endpoint, `/api/v1/secure/data`, that touched no data.

**Root cause.** Authentication was built and tested in isolation on a demo route and never applied to the endpoint that moves money.

**Fix.**

- Users register with a password, stored as a salted scrypt hash. `POST /auth/token` exchanges username and password for an HS256 JWT whose `sub` is the user id. Tokens expire after 15 minutes.
- The purchase endpoint requires `Authorization: Bearer <token>` and charges the token's `sub`. `user_id` is no longer a request field, and `extra="forbid"` turns an attempt to send one into a `422`.
- Decoding pins the algorithm to HS256 and requires `exp` and `sub`, so `alg=none`, expired, wrongly signed and subject-less tokens get a `401`.
- `/api/v1/secure/data` is removed.

**Verification.** The tests were committed first. On the old code, 11 requests with no token or a forged token, each naming a victim in the body, returned `201` and charged the victim. A request authenticated as user A but naming user B also returned `201` and charged B. With the fix all of them are rejected and both wallets are unchanged. 58 of 58 tests pass.

**Lesson.** A security control only counts where the risk is. Test it on the endpoint that moves money, not on a stand-in.

## INC-012: A dropped database connection returned 500 mid-purchase

- **Date:** 2026-12-05
- **Severity:** Medium
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** A new fault test terminates the API's database backend with `pg_terminate_backend` after the purchase has debited the wallet and decremented stock, but before it commits.

**Impact.** Postgres rolled the transaction back, so no money or stock was lost. The client got a `500 Internal Server Error` with a traceback in the logs. A 500 does not say whether the charge happened, so a client cannot know that a retry is safe. The cleanup code also called `rollback()` on the dead connection, which raised a second error.

While building the test, a second problem showed up: the purchase locked rows with `FOR UPDATE`. That lock also conflicts with the `FOR KEY SHARE` lock that any foreign-key insert into `orders` takes on the referenced user and product, so an unrelated order insert for the same user blocked a purchase.

**Root cause.** Database errors had no handler, and the connection helper assumed the connection was still alive when rolling back. `FOR UPDATE` is stronger than the update needs, because purchases never change key columns.

**Fix.**

- `psycopg2.OperationalError` and `InterfaceError` map to `503` with `Retry-After: 1` and a message saying nothing was charged.
- The connection helper skips `rollback()` on a dead connection and closes it instead of returning it to the pool.
- Row locks are `FOR NO KEY UPDATE`. It conflicts with itself, so purchases are serialized exactly as before, but it does not block foreign-key inserts.

**Verification.** `tests/concurrency/test_db_faults.py` holds an uncommitted order with the same idempotency key, so the API blocks on its insert after the debit, then kills the API's backend. It asserts a `503`, an unchanged wallet, unchanged stock and no order, and that the retry with the same key returns `201` and charges once. Against the old code the test first failed because the API never reached the insert (the `FOR UPDATE` lock wait). With the lock changed it failed with `500 == 503`. It passed 8 runs in a row after the fix. 77 of 77 tests pass.

**Lesson.** The database already makes a failed transaction safe. The API also has to tell the client that it was safe.

## INC-013: Over-long username or email returned 500

- **Date:** 2026-12-23
- **Severity:** Medium
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Found by the separate Java test suite, [java-test-automation](https://github.com/dannyc7765/java-test-automation), as its BUG_1. This repository's own tests did not catch it. The Java suite registers with a 101-character username and a 256-character email.

**Impact.** `POST /users` returned `500 Internal Server Error` with a traceback in the logs. No account was created. The client was told the server had failed when its input was wrong.

**Root cause.** The columns are `VARCHAR(100)` and `VARCHAR(255)`, but `UserCreateRequest` set no maximum length, so PostgreSQL refused the row and nothing handled that error. The purchase request already limited `product_id` to its column length. Registration was missed.

**Fix.** `username` has `max_length=100` and `email` has `max_length=255`, matching `init.sql`.

**Verification.** `tests/functional/test_unstorable_text.py` sends one character over each limit and expects a `422` naming the field and no new user. A positive control registers with exactly 100 and 255 characters and reads both back from the database. The tests were committed first, and both over-long cases failed with a 500 on the old code. 96 of 96 tests pass.

**Lesson.** A length limit in the schema needs the same limit in the request model, or the database reports the caller's mistake as a server error.

## INC-014: NUL character returned 500 on every endpoint

- **Date:** 2026-12-23
- **Severity:** Medium
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Found by the separate Java test suite, [java-test-automation](https://github.com/dannyc7765/java-test-automation), as its BUG_2. This repository's own tests did not catch it. The Java suite sends `\u0000` inside a username and a product id.

**Impact.** `POST /users`, `POST /auth/token` and `POST /api/v1/orders/purchase` all returned a 500. Registration and login need no account, so anyone could fill the error log. Nothing was stored or charged.

**Root cause.** JSON strings may contain NUL, but PostgreSQL text may not. The models accepted any string, and psycopg2 raised an error that nothing handled.

**Fix.** A shared `StorableText` type in `src/models/text.py` refuses NUL. It is used for `username` and `email` at registration, `username` at login, and `product_id` on a purchase. Passwords are hashed and never sent to the database as text, so they may contain NUL.

**Verification.** `tests/functional/test_unstorable_text.py` sends a NUL in each of those four fields and expects a `422` naming the field, with no user created and nothing charged. The tests were committed first, and all four failed with a 500 on the old code. 96 of 96 tests pass.

**Lesson.** Valid JSON is not always storable. Fields that reach the database need a type that knows what the database accepts.

## INC-015: Invalid Unicode returned 500 on every endpoint

- **Date:** 2026-12-23
- **Severity:** Medium
- **Type:** System defect + test gap
- **Status:** Resolved

**Trigger.** Found by a manual check while testing the fix for INC-013 and INC-014, not by the Java suite and not by this repository's tests. The check sent `"\ud800"`, half of a surrogate pair, at registration and login. A separate review then found that purchases failed too and identified the two causes below.

**Impact.** All three endpoints returned a 500. Registration and login need no account, so anyone could fill the error log. Nothing was stored or charged.

**Root cause.** JSON can carry half of a surrogate pair, but UTF-8 cannot encode it. Two places failed:

- **The error response.** Validation usually refused the text, but FastAPI's default 422 body repeats the submitted input, and Starlette failed to encode it. A purchase with a quantity of `NaN` failed in the same place, because the response could not repeat that value either.
- **The login password.** `TokenRequest.password` had no constraint, so the text passed validation and failed when `verify_password` encoded it.

**Fix.**

- A handler for validation errors returns the same status and `detail` list, with only `loc`, `msg` and `type` in each error. It writes the body as ASCII JSON, so no text in an error can break the response. Rejected passwords are no longer sent back to the caller.
- `TokenRequest.password` uses a new `Utf8Text` type, which refuses text that cannot be encoded.

**Verification.** `tests/functional/test_invalid_unicode.py` sends the text in every string field of the three endpoints, and in the value and the name of an unknown purchase field. Each expects a `422` naming the field (or the body, when the field name itself is invalid), with no user created and nothing charged. The tests were committed first, and all eight of these cases failed with a 500 on the old code, as did the `NaN` case. Positive controls register and log in with emoji and accented letters. 96 of 96 tests pass.

**Lesson.** The error path handles the worst input, so it needs hostile tests too. An error response should not repeat what it was sent.

---

## Design notes

The reasoning behind the fixes, in the form it usually comes up in review.

- **Pessimistic vs optimistic locking.** `SELECT ... FOR NO KEY UPDATE` serializes writers on the contested row (it was `FOR UPDATE` until [INC-012](#inc-012-a-dropped-database-connection-returned-500-mid-purchase)). For a scarce item with many simultaneous buyers ([INC-001](#inc-001-concurrent-purchases-oversold-inventory)), optimistic version checks would mostly fail and retry, so the lock is cheaper and gives losing requests a deterministic `409`.
- **Isolation level.** Under the default `READ COMMITTED`, two transactions can read the same row state unless one takes a lock, which is exactly the INC-001 race. A targeted row lock fixes it without moving the whole system to `SERIALIZABLE`.
- **Lock ordering.** The purchase endpoint always takes the user row lock before the product row lock ([INC-006](#inc-006-purchase-endpoint-never-charged-the-wallet)). Requests from the same user serialize on the user row, requests from different users contend only on the product row, and no code path takes the locks in the opposite order, so there is no lock cycle.
- **Contract strictness.** Unknown fields fail validation on the order and purchase models ([INC-010](#inc-010-two-money-paths-one-trusting-a-client-supplied-price)) so schema drift is caught at the boundary. Extending that to the remaining models is an open item.

## Operational rules

These rules came out of the incidents above.

1. **Deterministic test isolation.** A unit or contract test must not require a running service (database, API, queue). If it fails when the services are down, it is an integration test and is tagged accordingly. A connection attempt to a deliberately closed local port, used to test client error handling, is deterministic and does not break this rule.
2. **Dual verification.** A state-changing operation is never verified by its HTTP status alone. The test also queries the database directly, and a rejection test asserts the database is unchanged.
3. **Schema drift: zero tolerance.** Unexpected fields, changed casing, or type conversions must fail at the schema boundary, before application logic runs.
4. **Red before green.** Every defect gets a failing regression test first, so the test is proven capable of failing before the fix makes it pass. The commit history shows the failing test, then the fix.
5. **Hostile data belongs in the matrix.** Test data generators and parametrized cases must include invalid and boundary values, not only valid ones. A suite that only sends valid input measures the happy path (INC-004).
6. **Fix the cause, not the symptom.** Do not loosen a contract to turn a test green. Widening `UUID` to `UUID | str` to quiet a strict test client let malformed IDs reach the database and caused the 500s in INC-005.
7. **A test fix must not hide a product defect.** When a test fails with a 500, decide what the API *should* have returned before editing the test. Seeding a missing user once fixed a failing test and left the API's 500 for an unknown user in place until INC-005.
8. **Defaults must fail loudly.** A wrong default that connects to a real server is worse than one that errors. Configuration comes from one place.
9. **Every negative test needs a positive control.** Pair a rejection test with an acceptance test that differs in exactly one variable. Otherwise a 401 or 400 could come from any cause.
10. **Documentation claims are test-backed.** Every behavior the README promises maps to a named test. An unbacked claim gets a test or gets deleted (INC-006).
11. **Published artifacts must not contain credentials.** Test IDs, parameters, and report data are committed and served publicly, so they are never derived from tokens or secrets (INC-007).
12. **Never assume file ownership across a container boundary.** Fix ownership explicitly before any host-side step writes into a directory a container created (INC-008).
13. **Log incidents when they happen.** Every system or CI defect gets an entry here with root cause and permanent remediation.

## Open items

Known gaps, listed so they are decisions and not surprises.

- **No database CHECK on `orders.total_amount`.** The application now rejects negative totals, but the schema would still accept one. Fix: `CHECK (total_amount >= 0)`.
- **Idempotency keys are optional.** A client that omits `Idempotency-Key` and retries still creates a second order.
- **In-process rate limiter.** The purchase limit (per user, sliding window) lives in one process, so it is only correct with a single worker. A shared store (for example Redis) is required to scale out. `POST /auth/token` has no rate limit yet.
- **`UserResponse.user_id` is still `UUID | str`.** Tighten it to `UUID`; the strict-client workaround that needed the union is gone.
- **Host database port is hardcoded** as `5439:5432` in `docker-compose.yml`. Parameterize it as `${DB_PORT:-5439}:5432`.
- **No static analysis.** No `mypy`/`pyright` or `ruff` is configured, so interface mismatches are caught at test runtime instead of before it.
- **No fault-injection check on dual verification.** The database assertions have not been proven to fail when the database misbehaves (for example a trigger that silently suppresses an update).
- **Test-only secrets are committed in `docker-compose.yml`.** The database password and `JWT_SECRET` are acceptable for a hermetic test harness. A deployed service would inject them from a secret store.
- **`extra="forbid"` is only on `OrderResponse` and `PurchaseRequest`.** `UserCreateRequest`, `UserResponse`, and `ProductResponse` still ignore unknown fields.
- **`contents: write` is granted to the whole workflow.** It should be scoped to the deploy job only.
- **Old Allure report data on `gh-pages` still contains the expired test tokens.** They are allowlisted in `.gitleaks.toml`, not removed from history.
# Transactional API Engine

[![API Engine Test Pipeline](https://github.com/dannyc7765/transactional-api-engine/actions/workflows/api-tests.yml/badge.svg)](https://github.com/dannyc7765/transactional-api-engine/actions/workflows/api-tests.yml)
[![Live Allure Report](https://img.shields.io/badge/Allure_Report-Live_Telemetry-brightgreen?logo=allure)](https://dannyc7765.github.io/transactional-api-engine/)

A transactional REST API (FastAPI + PostgreSQL) built to be attacked: row-level locking prevents overselling and wallet overdraw under concurrent requests, and a Docker Compose test harness proves it in CI, with results published as an Allure report.

## System Architecture

```text
+-----------------------------------------------------------------------------------+
|                                Docker Network                                     |
|                                                                                   |
|  +---------------------+        HTTP/REST          +---------------------------+  |
|  |     test-runner     | ------------------------> |            api            |  |
|  |   (pytest-asyncio)  |                           |     (FastAPI/Uvicorn)     |  |
|  +---------------------+                           +---------------------------+  |
|             |                                                    |                |
|             | Direct DB Assertions                               | Connection Pool|
|             | (psycopg2)                                         | (Row Locking)  |
|             v                                                    v                |
|  +-----------------------------------------------------------------------------+  |
|  |                                      db                                     |  |
|  |                            (PostgreSQL 15 Alpine)                           |  |
|  +-----------------------------------------------------------------------------+  |
+-----------------------------------------------------------------------------------+
```

## Test Telemetry & Quality Engineering

Every defect found and fixed during hardening is documented in [INCIDENTS.md](INCIDENTS.md).

The [live Allure report](https://dannyc7765.github.io/transactional-api-engine/) is published from `main` on every merge. The overview shows the full run, and the suites view shows what each test protects.

![Allure report: all passing tests across concurrency, functional and contract suites](docs/allure-overview.png)

![Allure suites view showing the concurrency tests that guard against overselling and wallet overdraw](docs/allure-suites.png)

The suite is organized into three tagged suites (`pytest -m concurrency|functional|contract`):

* **Concurrency:** PostgreSQL row-level locking under concurrent load, covering stock (no overselling, including multi-unit orders), wallets (no overdraw) and charging (exactly one buyer is charged). Also JWT boundary faults (expiry, bad signature, `alg=none`), rate limiting, malformed payloads and client timeouts.
* **Functional (23):** Transaction lifecycles verified against both the API response and the database, input validation (invalid quantities, unknown fields such as a client-supplied price), error-code mapping (404/409/422), and database constraints (positive price, order -> product foreign key). Every test creates its own users and products and deletes them afterwards.
* **Contract (7):** Strict schema validation (unknown fields rejected, types and enums enforced) and typed-client error handling. Live API responses are validated against the same models inside the functional suite.

## Status codes

`POST /api/v1/orders/purchase` checks in this order, and the first failure decides the response:

| Code | Meaning |
|------|---------|
| `401` | Missing, malformed, expired or forged bearer token |
| `429` | Purchase rate limit exceeded for this user (`Retry-After` header set) |
| `422` | Invalid body (unknown field, missing `product_id`, quantity outside 1 to 1000), an empty or over-long `Idempotency-Key`, or a key reused with a different body |
| `404` | The token's user, or the product, does not exist |
| `409` | Not enough stock for the requested quantity |
| `402` | Not enough money in the wallet for price x quantity |
| `201` | Order placed; wallet charged and stock reduced |
| `503` | Database connection lost mid-request; the transaction rolled back and nothing was charged (`Retry-After` set) |

Insufficient funds is always `402`, never `400` or `422`: `422` is reserved for requests that fail validation, and `402` is a business rule the client can act on. Nothing is charged for any response other than `201`.

## Design Decisions & Known Limitations

* Money is `Decimal` end to end: validated at the model boundary, stored as `NUMERIC(12,2)`, and read back exactly by the test helpers.
* There is one money path, `POST /api/v1/orders/purchase`. The price is always read from the locked `products` row, never taken from the client, and unknown request fields are rejected with `422`.
* Lock order is always user -> product to avoid deadlocks.
* The rate limiter is in-process (single worker only); a shared store such as Redis is needed for horizontal scale.
* Optional `Idempotency-Key` header on purchase, unique per user: a retry with the same key and body returns the original order (same `order_id`, `201`) without charging again.
* Test credentials in `docker-compose.yml` are fixtures for the hermetic harness; secret scanning runs in CI (`.gitleaks.toml`).

## Local Pipeline Execution

Spin up isolated dependencies, await health checks, run the functional, contract and concurrency suites, and tear down:

```bash
docker compose up --build --abort-on-container-exit --exit-code-from test-runner
```

## How this was built

I built this project with AI coding assistants (Claude Code). I designed the test strategy, reviewed the code, and can explain what each test checks and why it is there.

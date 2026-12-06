# AI Log

This project was built with Claude Code. I set the requirements and reviewed the changes. This log is based on the git history, the pull request descriptions, [INCIDENTS.md](INCIDENTS.md) and my own record of who made each decision.

## Decisions and who made them

- **Merged `/orders` into `/purchase`.** Claude Code proposed options A and B and recommended B. A separate AI review agreed. I chose B because with one money path, authentication, rate limiting and idempotency each only have to be built once. `POST /orders` and `OrderCreateRequest` were removed, and `POST /api/v1/orders/purchase` became the only endpoint that moves money. It takes the price from the product row and accepts a `quantity`. See PR #14 and [INC-010](INCIDENTS.md#inc-010-two-money-paths-one-trusting-a-client-supplied-price).
- **Per-test product fixtures.** Recommended by a separate AI code review, and I adopted them. The `make_product(price, stock)` fixture creates a product for each test and deletes it, with its orders, on teardown. The product that tests used to share was removed from `init.sql`. See PR #14.
- **`extra="forbid"`.** Recommended by a separate AI code review, and I adopted it. `PurchaseRequest` rejects unknown fields with a `422`, so a client can't send `quantity`, `price` or `user_id` and have it silently ignored. See PR #14, PR #15 and [INC-011](INCIDENTS.md#inc-011-purchase-charged-whichever-user-the-request-body-named).

## Mistakes caught in review

- **[INC-010](INCIDENTS.md#inc-010-two-money-paths-one-trusting-a-client-supplied-price): two money paths, one trusting a client-supplied price.** Found in a separate AI code review (Claude, in chat), not by me and not by the tests. `POST /orders` charged a price taken from the request body, so anyone could buy anything for $0.01. `POST /api/v1/orders/purchase` silently ignored `quantity`. Fixed in PR #14.
- **[INC-011](INCIDENTS.md#inc-011-purchase-charged-whichever-user-the-request-body-named): purchase charged whichever user the request body named.** Found in a separate AI code review (Claude, in chat), not by me and not by the tests. The purchase endpoint took `user_id` from the body and required no credentials, so anyone who knew a user id could spend that user's wallet. Fixed in PR #15.

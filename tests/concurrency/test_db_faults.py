"""A database connection killed mid-purchase rolls back everything, and the API recovers."""
import os
import threading
import time
import uuid
from decimal import Decimal

import httpx

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"


def _wait_for_blocked_insert(db_client, timeout: float = 5.0) -> int:
    """PID of the API backend that has debited the wallet and is now blocked inserting the order."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with db_client.get_cursor() as cur:
            cur.execute(
                "SELECT pid FROM pg_stat_activity "
                "WHERE pid <> pg_backend_pid() AND wait_event_type = 'Lock' AND query LIKE 'INSERT INTO orders%%';"
            )
            row = cur.fetchone()
        if row:
            return row["pid"]
        time.sleep(0.05)
    with db_client.get_cursor() as cur:
        cur.execute("SELECT pid, state, wait_event_type, left(query, 80) AS q FROM pg_stat_activity WHERE datname = current_database();")
        rows = cur.fetchall()
    raise AssertionError(f"API never blocked on the order insert: {rows}")


def test_connection_killed_mid_purchase_rolls_back_wallet_and_stock(make_db_user, make_product, auth_headers, db_client):
    user_id = make_db_user("100.00")
    product_id = make_product(price="10.00", stock=5)
    key = f"fault-{uuid.uuid4()}"

    # Hold an uncommitted order with the same (user, key). The API's INSERT must wait on the unique index,
    # after it has already debited the wallet and decremented stock inside its own transaction.
    with db_client.get_connection() as blocker:
        with blocker.cursor() as cur:
            cur.execute(
                "INSERT INTO orders (order_id, user_id, item_id, quantity, total_amount, status, idempotency_key) "
                "VALUES (%s, %s, %s, 1, 10.00, 'PENDING', %s);",
                (str(uuid.uuid4()), user_id, product_id, key),
            )

        result: dict = {}

        def _purchase():
            result["res"] = httpx.post(
                f"{BASE_URL}{PURCHASE}", json={"product_id": product_id},
                headers={**auth_headers(user_id), "Idempotency-Key": key}, timeout=10.0,
            )

        thread = threading.Thread(target=_purchase)
        thread.start()
        try:
            pid = _wait_for_blocked_insert(db_client)
            with blocker.cursor() as cur:
                cur.execute("SELECT pg_terminate_backend(%s);", (pid,))
        finally:
            blocker.rollback()
            thread.join(timeout=10)

    res = result["res"]
    assert res.status_code == 503, res.text
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("100.00")
    assert db_client.get_product_stock(product_id) == 5
    with db_client.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM orders WHERE user_id = %s;", (user_id,))
        assert cur.fetchone()["n"] == 0

    # The API recovers: the same request now succeeds and charges exactly once.
    retry = httpx.post(
        f"{BASE_URL}{PURCHASE}", json={"product_id": product_id},
        headers={**auth_headers(user_id), "Idempotency-Key": key}, timeout=10.0,
    )
    assert retry.status_code == 201
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("90.00")
    assert db_client.get_product_stock(product_id) == 4

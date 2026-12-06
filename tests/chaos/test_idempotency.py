"""Idempotency-Key on purchase: a retried request returns the original order and charges once."""
import asyncio
import os
import uuid
from decimal import Decimal

import httpx
import pytest

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"


def _orders(db_client, user_id: str) -> list[dict]:
    with db_client.get_cursor() as cur:
        cur.execute("SELECT order_id, quantity, total_amount FROM orders WHERE user_id = %s;", (user_id,))
        return cur.fetchall()


def _post(headers: dict, key: str | None, body: dict) -> httpx.Response:
    extra = {"Idempotency-Key": key} if key is not None else {}
    return httpx.post(f"{BASE_URL}{PURCHASE}", json=body, headers={**headers, **extra}, timeout=10.0)


@pytest.fixture
def item(make_product) -> str:
    return make_product(price="10.00", stock=100)


@pytest.mark.asyncio
async def test_same_key_sent_10_times_concurrently_charges_once(make_db_user, item, auth_headers, db_client):
    user_id = make_db_user("100.00")
    headers = {**auth_headers(user_id), "Idempotency-Key": f"key-{uuid.uuid4()}"}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=headers) as client:
        responses = await asyncio.gather(*[client.post(PURCHASE, json={"product_id": item}) for _ in range(10)])

    assert [r.status_code for r in responses] == [201] * 10
    order_ids = {r.json()["order_id"] for r in responses}
    assert len(order_ids) == 1, order_ids
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("90.00")
    assert db_client.get_product_stock(item) == 99
    orders = _orders(db_client, user_id)
    assert len(orders) == 1
    assert str(orders[0]["order_id"]) == order_ids.pop()


def test_sequential_retry_returns_the_original_order(make_db_user, item, auth_headers, db_client):
    user_id = make_db_user("100.00")
    key = f"key-{uuid.uuid4()}"

    first = _post(auth_headers(user_id), key, {"product_id": item, "quantity": 2})
    retry = _post(auth_headers(user_id), key, {"product_id": item, "quantity": 2})

    assert first.status_code == retry.status_code == 201
    assert retry.json() == first.json()
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("80.00")
    assert db_client.get_product_stock(item) == 98


def test_different_keys_are_different_orders(make_db_user, item, auth_headers, db_client):
    # Positive control: the key, not the body, is what deduplicates.
    user_id = make_db_user("100.00")
    a = _post(auth_headers(user_id), f"key-{uuid.uuid4()}", {"product_id": item})
    b = _post(auth_headers(user_id), f"key-{uuid.uuid4()}", {"product_id": item})

    assert a.status_code == b.status_code == 201
    assert a.json()["order_id"] != b.json()["order_id"]
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("80.00")


def test_same_key_from_two_users_is_two_orders(make_db_user, item, auth_headers, db_client):
    key = f"shared-{uuid.uuid4()}"
    user_a, user_b = make_db_user("100.00"), make_db_user("100.00")

    a = _post(auth_headers(user_a), key, {"product_id": item})
    b = _post(auth_headers(user_b), key, {"product_id": item})

    assert a.status_code == b.status_code == 201
    assert a.json()["order_id"] != b.json()["order_id"]
    assert db_client.get_user_balance(uuid.UUID(user_a)) == Decimal("90.00")
    assert db_client.get_user_balance(uuid.UUID(user_b)) == Decimal("90.00")


def test_reusing_a_key_with_a_different_body_is_422_and_charges_nothing(make_db_user, item, auth_headers, db_client):
    user_id = make_db_user("100.00")
    key = f"key-{uuid.uuid4()}"
    assert _post(auth_headers(user_id), key, {"product_id": item, "quantity": 1}).status_code == 201

    res = _post(auth_headers(user_id), key, {"product_id": item, "quantity": 3})

    assert res.status_code == 422
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("90.00")
    assert len(_orders(db_client, user_id)) == 1


@pytest.mark.parametrize("key", ["", "x" * 256], ids=["empty", "too_long"])
def test_invalid_key_is_422(make_db_user, item, auth_headers, db_client, key):
    user_id = make_db_user("100.00")
    res = _post(auth_headers(user_id), key, {"product_id": item})
    assert res.status_code == 422
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("100.00")

"""Purchase rate limiting is per authenticated user, not per IP."""
import asyncio
import os
import time
import uuid
from decimal import Decimal

import httpx
import pytest

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"
LIMIT = int(os.getenv("RATE_LIMIT_PURCHASES", "20"))
WINDOW = float(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "10"))

pytestmark = pytest.mark.functional


async def _burst(headers: dict, product_id: str, n: int) -> list[httpx.Response]:
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=headers) as client:
        return await asyncio.gather(*[client.post(PURCHASE, json={"product_id": product_id}) for _ in range(n)])


@pytest.fixture
def cheap_item(make_product) -> str:
    return make_product(price="1.00", stock=1000)


@pytest.mark.asyncio
async def test_purchases_over_the_limit_get_429_and_are_not_charged(make_db_user, cheap_item, auth_headers, db_client):
    user_id = make_db_user("1000.00")

    responses = await _burst(auth_headers(user_id), cheap_item, LIMIT + 10)

    codes = [r.status_code for r in responses]
    assert codes.count(201) == LIMIT, codes
    assert codes.count(429) == 10, codes
    assert all("Retry-After" in r.headers for r in responses if r.status_code == 429)
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("1000.00") - LIMIT
    assert db_client.get_product_stock(cheap_item) == 1000 - LIMIT


@pytest.mark.asyncio
async def test_limit_is_per_user_not_per_ip(make_db_user, cheap_item, auth_headers):
    user_a = make_db_user("1000.00")
    user_b = make_db_user("1000.00")

    await _burst(auth_headers(user_a), cheap_item, LIMIT)
    # Same client IP, different user: still allowed.
    res_b = httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": cheap_item}, headers=auth_headers(user_b))
    res_a = httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": cheap_item}, headers=auth_headers(user_a))

    assert res_b.status_code == 201
    assert res_a.status_code == 429


@pytest.mark.asyncio
async def test_limit_resets_after_the_window(make_db_user, cheap_item, auth_headers):
    user_id = make_db_user("1000.00")
    await _burst(auth_headers(user_id), cheap_item, LIMIT)
    assert httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": cheap_item}, headers=auth_headers(user_id)).status_code == 429

    time.sleep(WINDOW + 0.5)

    res = httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": cheap_item}, headers=auth_headers(user_id))
    assert res.status_code == 201


def test_unauthenticated_requests_get_401_not_429(cheap_item):
    codes = [httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": cheap_item}).status_code for _ in range(LIMIT + 5)]
    assert set(codes) == {401}


@pytest.mark.parametrize("path", ["/api/v1/limited/resource", "/api/v1/chaos/delay"])
def test_demo_endpoints_are_removed(path):
    assert httpx.get(f"{BASE_URL}{path}", timeout=5.0).status_code == 404

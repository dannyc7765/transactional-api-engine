import asyncio
import os

import httpx
import pytest

from src.database.db_client import DatabaseClient

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"


@pytest.fixture
def chaos_user(make_db_user) -> str:
    return make_db_user("1000.00")


@pytest.mark.asyncio
async def test_concurrent_purchases_prevent_overselling(
    chaos_user: str, limited_item: str, db_client: DatabaseClient, auth_headers
):
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=auth_headers(chaos_user)) as client:
        payload = {"product_id": limited_item}
        responses = await asyncio.gather(*[client.post(PURCHASE, json=payload) for _ in range(10)])

    status_codes = [r.status_code for r in responses]

    assert status_codes.count(201) == 1, f"Expected exactly one 201, got: {status_codes}"
    assert status_codes.count(409) == 9, f"Expected nine 409s, got: {status_codes}"
    assert db_client.get_product_stock(limited_item) == 0


@pytest.mark.asyncio
async def test_concurrent_multi_unit_purchases_never_oversell(
    chaos_user: str, make_product, db_client: DatabaseClient, auth_headers
):
    # 5 units, 4 concurrent requests for 2 each: only 2 can be filled, and stock must end at exactly 1.
    product_id = make_product(price="1.00", stock=5)
    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=auth_headers(chaos_user)) as client:
        payload = {"product_id": product_id, "quantity": 2}
        responses = await asyncio.gather(*[client.post(PURCHASE, json=payload) for _ in range(4)])

    status_codes = [r.status_code for r in responses]
    assert status_codes.count(201) == 2, status_codes
    assert status_codes.count(409) == 2, status_codes
    assert db_client.get_product_stock(product_id) == 1


def test_serialized_purchases_baseline(chaos_user: str, limited_item: str, db_client: DatabaseClient, auth_headers):
    with httpx.Client(base_url=BASE_URL, timeout=5.0, headers=auth_headers(chaos_user)) as client:
        responses = [
            client.post(PURCHASE, json={"product_id": limited_item})
            for _ in range(2)
        ]

    assert responses[0].status_code == 201
    assert responses[1].status_code == 409
    assert db_client.get_product_stock(limited_item) == 0

import asyncio
import os
import uuid

import allure
import httpx
import pytest
from decimal import Decimal

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"


def _order_count(db_client, user_id: str) -> int:
    with db_client.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM orders WHERE user_id = %s;", (user_id,))
        return cur.fetchone()["n"]


@allure.severity(allure.severity_level.BLOCKER)
@allure.title("10 concurrent $30 purchases on a $100 wallet: exactly 3 succeed, balance ends at $10")
@pytest.mark.asyncio
async def test_concurrent_purchases_never_overdraw_wallet(make_db_user, make_product, db_client, auth_headers):
    user_id = make_db_user("100.00")
    # Plenty of stock, so the wallet is the only thing that can run out.
    product_id = make_product(price="30.00", stock=100)
    body = {"product_id": product_id}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=auth_headers(user_id)) as client:
        responses = await asyncio.gather(*[client.post(PURCHASE, json=body) for _ in range(10)])

    codes = [r.status_code for r in responses]
    assert codes.count(201) == 3, codes
    assert codes.count(402) == 7, codes
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("10.00")
    assert _order_count(db_client, user_id) == 3
    assert db_client.get_product_stock(product_id) == 97


@allure.severity(allure.severity_level.BLOCKER)
@allure.title("8 different users race for 1 item: exactly one is charged, seven are not")
@pytest.mark.asyncio
async def test_concurrent_purchases_by_different_users_charge_exactly_one(
    make_db_user, db_client, limited_item, auth_headers
):
    users = [make_db_user("100.00") for _ in range(8)]

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0) as client:
        responses = await asyncio.gather(
            *[client.post(PURCHASE, json={"product_id": limited_item}, headers=auth_headers(u)) for u in users]
        )

    codes = [r.status_code for r in responses]
    assert codes.count(201) == 1, codes
    assert codes.count(409) == 7, codes
    balances = sorted(db_client.get_user_balance(uuid.UUID(u)) for u in users)
    assert balances == [Decimal("90.00")] + [Decimal("100.00")] * 7
    assert db_client.get_product_stock(limited_item) == 0


@allure.severity(allure.severity_level.CRITICAL)
@allure.title("4 concurrent $0.10 purchases on a $0.30 wallet: exactly 3 succeed and the balance is exactly $0.00")
@pytest.mark.asyncio
async def test_small_amounts_leave_wallet_at_exact_zero(make_db_user, make_product, db_client, auth_headers):
    user_id = make_db_user("0.30")
    product_id = make_product(price="0.10", stock=100)
    body = {"product_id": product_id}

    async with httpx.AsyncClient(base_url=BASE_URL, timeout=10.0, headers=auth_headers(user_id)) as client:
        responses = await asyncio.gather(*[client.post(PURCHASE, json=body) for _ in range(4)])

    codes = [r.status_code for r in responses]
    assert codes.count(201) == 3, codes
    assert codes.count(402) == 1, codes
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("0.00")
    assert _order_count(db_client, user_id) == 3

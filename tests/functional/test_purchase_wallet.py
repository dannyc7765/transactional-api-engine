import uuid

import allure

from decimal import Decimal

PURCHASE = "/api/v1/orders/purchase"


@allure.severity(allure.severity_level.CRITICAL)
def test_purchase_charges_wallet_and_decrements_stock(api_client, make_db_user, db_client, limited_item, auth_headers):
    user_id = make_db_user("100.00")

    res = api_client._client.post(PURCHASE, json={"product_id": limited_item}, headers=auth_headers(user_id))

    assert res.status_code == 201
    assert Decimal(res.json()["total_amount"]) == Decimal("10.00")
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("90.00")
    assert db_client.get_product_stock(limited_item) == 0
    order = db_client.get_order_by_id(uuid.UUID(res.json()["order_id"]))
    assert order["total_amount"] == Decimal("10.00")


@allure.severity(allure.severity_level.CRITICAL)
def test_purchase_with_insufficient_funds_changes_nothing(
    api_client, make_db_user, db_client, limited_item, auth_headers
):
    user_id = make_db_user("5.00")

    res = api_client._client.post(PURCHASE, json={"product_id": limited_item}, headers=auth_headers(user_id))

    assert res.status_code == 400
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("5.00")
    assert db_client.get_product_stock(limited_item) == 1
    with db_client.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM orders WHERE user_id = %s;", (user_id,))
        assert cur.fetchone()["n"] == 0
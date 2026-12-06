"""The README's status-code rule for POST /api/v1/orders/purchase, one case per row.

Checks run in this order and the first failure wins: user (404), product (404), stock (409), funds (402).
"""
import uuid
from decimal import Decimal

import pytest

PURCHASE = "/api/v1/orders/purchase"

pytestmark = pytest.mark.functional


@pytest.mark.parametrize(
    "case,balance,price,stock,quantity,expected",
    [
        ("missing_user", "100.00", "10.00", 5, 1, 404),
        ("missing_product", "100.00", None, None, 1, 404),
        ("out_of_stock", "100.00", "10.00", 0, 1, 409),
        ("insufficient_funds", "5.00", "10.00", 5, 1, 402),
        ("out_of_stock_and_insufficient_funds", "5.00", "10.00", 0, 1, 409),
        ("success", "100.00", "10.00", 5, 1, 201),
    ],
)
def test_purchase_status_code_rule(
    api_client, make_db_user, make_product, auth_headers, db_client, case, balance, price, stock, quantity, expected
):
    user_id = str(uuid.uuid4()) if case == "missing_user" else make_db_user(balance)
    product_id = f"missing-{uuid.uuid4()}" if price is None else make_product(price=price, stock=stock)

    res = api_client._client.post(PURCHASE, json={"product_id": product_id, "quantity": quantity}, headers=auth_headers(user_id))

    assert res.status_code == expected, res.text
    if expected != 201 and case != "missing_user":
        assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal(balance)

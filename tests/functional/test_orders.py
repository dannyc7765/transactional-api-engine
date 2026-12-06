from decimal import Decimal
from uuid import UUID

from src.models.order import OrderStatus

PURCHASE = "/api/v1/orders/purchase"


def test_multi_unit_purchase_transactional_integrity(api_client, db_client, make_db_user, make_product, auth_headers):
    user_id = make_db_user("100.00")
    product_id = make_product(price="20.00", stock=5)

    res = api_client._client.post(
        PURCHASE, json={"product_id": product_id, "quantity": 2}, headers=auth_headers(user_id)
    )

    # 1. API Verification
    assert res.status_code == 201
    body = res.json()
    assert set(body) == {"order_id", "product_id", "quantity", "total_amount", "status"}
    assert body["product_id"] == product_id
    assert body["quantity"] == 2
    assert Decimal(body["total_amount"]) == Decimal("40.00")
    assert body["status"] == OrderStatus.CONFIRMED.value

    # 2. Database Dual-Verification: charged the server-side price times quantity, stock reduced by quantity
    assert db_client.get_user_balance(UUID(user_id)) == Decimal("60.00")
    assert db_client.get_product_stock(product_id) == 3
    db_order = db_client.get_order_by_id(UUID(body["order_id"]))
    assert db_order is not None
    assert str(db_order["user_id"]) == user_id
    assert db_order["quantity"] == 2
    assert db_order["total_amount"] == Decimal("40.00")
    assert db_order["status"] == "CONFIRMED"


def test_insufficient_funds_state_rollback(api_client, db_client, make_db_user, make_product, auth_headers):
    user_id = make_db_user("25.00")
    product_id = make_product(price="20.00", stock=5)

    # 2 x 20.00 = 40.00 > 25.00, even though a single unit would be affordable
    res = api_client._client.post(
        PURCHASE, json={"product_id": product_id, "quantity": 2}, headers=auth_headers(user_id)
    )
    assert res.status_code == 402

    # Database Dual-Verification: balance and stock unchanged, no orders persisted
    assert db_client.get_user_balance(UUID(user_id)) == Decimal("25.00")
    assert db_client.get_product_stock(product_id) == 5
    with db_client.get_cursor() as cursor:
        cursor.execute("SELECT order_id FROM orders WHERE user_id = %s;", (user_id,))
        assert cursor.fetchall() == []

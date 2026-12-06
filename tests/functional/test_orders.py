from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from src.models.order import OrderStatus
from src.models.user import UserCreateRequest, UserResponse

PURCHASE = "/api/v1/orders/purchase"


@pytest.fixture
def created_user(api_client, db_client):
    created_user_ids = []

    def _create(balance: str) -> UUID:
        unique_suffix = uuid4().hex[:8]
        req = UserCreateRequest(
            username=f"user_{unique_suffix}",
            email=f"user_{unique_suffix}@example.com",
            initial_deposit=Decimal(balance),
        )
        _, user = api_client.post("/users", payload=req, response_model=UserResponse)
        user_uuid = UUID(str(user.user_id))
        created_user_ids.append(user_uuid)
        return user_uuid

    yield _create

    for uid in created_user_ids:
        db_client.delete_user(uid)


def test_multi_unit_purchase_transactional_integrity(api_client, db_client, created_user, make_product):
    user_uuid = created_user("100.00")
    product_id = make_product(price="20.00", stock=5)

    res = api_client._client.post(PURCHASE, json={"user_id": str(user_uuid), "product_id": product_id, "quantity": 2})

    # 1. API Verification
    assert res.status_code == 201
    body = res.json()
    assert set(body) == {"order_id", "product_id", "quantity", "total_amount", "status"}
    assert body["product_id"] == product_id
    assert body["quantity"] == 2
    assert Decimal(body["total_amount"]) == Decimal("40.00")
    assert body["status"] == OrderStatus.CONFIRMED.value

    # 2. Database Dual-Verification: charged the server-side price times quantity, stock reduced by quantity
    assert db_client.get_user_balance(user_uuid) == Decimal("60.00")
    assert db_client.get_product_stock(product_id) == 3
    db_order = db_client.get_order_by_id(UUID(body["order_id"]))
    assert db_order is not None
    assert db_order["quantity"] == 2
    assert db_order["total_amount"] == Decimal("40.00")
    assert db_order["status"] == "CONFIRMED"


def test_insufficient_funds_state_rollback(api_client, db_client, created_user, make_product):
    user_uuid = created_user("25.00")
    product_id = make_product(price="20.00", stock=5)

    # 2 x 20.00 = 40.00 > 25.00, even though a single unit would be affordable
    res = api_client._client.post(PURCHASE, json={"user_id": str(user_uuid), "product_id": product_id, "quantity": 2})
    assert res.status_code == 400

    # Database Dual-Verification: balance and stock unchanged, no orders persisted
    assert db_client.get_user_balance(user_uuid) == Decimal("25.00")
    assert db_client.get_product_stock(product_id) == 5
    with db_client.get_cursor() as cursor:
        cursor.execute("SELECT order_id FROM orders WHERE user_id = %s;", (str(user_uuid),))
        assert cursor.fetchall() == []

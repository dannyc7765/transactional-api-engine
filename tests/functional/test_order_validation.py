from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from src.models.user import UserResponse

PURCHASE = "/api/v1/orders/purchase"
START_BALANCE = Decimal("100.00")
START_STOCK = 5


@pytest.fixture
def funded_user(api_client, factory, user_tracker) -> UUID:
    payload = factory.create_user_payload(initial_deposit=START_BALANCE)
    _, user = api_client.post("/users", payload=payload, response_model=UserResponse)
    user_id = UUID(str(user.user_id))
    user_tracker.append(user_id)
    return user_id


@pytest.fixture
def product(make_product) -> str:
    return make_product(price="10.00", stock=START_STOCK)


def _assert_unchanged(db_client, user_id: UUID, product_id: str) -> None:
    assert db_client.get_user_balance(user_id) == START_BALANCE
    assert db_client.get_product_stock(product_id) == START_STOCK
    with db_client.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM orders WHERE user_id = %s;", (str(user_id),))
        assert cur.fetchone()["n"] == 0


@pytest.mark.functional
@pytest.mark.parametrize(
    "quantity",
    [0, -1, 1001, "two"],
    ids=["zero_quantity", "negative_quantity", "over_max_quantity", "non_integer_quantity"],
)
def test_purchase_rejects_invalid_quantity_and_changes_nothing(api_client, db_client, funded_user, product, quantity):
    res = api_client._client.post(
        PURCHASE, json={"user_id": str(funded_user), "product_id": product, "quantity": quantity}
    )
    assert res.status_code == 422
    _assert_unchanged(db_client, funded_user, product)


@pytest.mark.functional
def test_purchase_accepts_valid_payload_positive_control(api_client, db_client, funded_user, product):
    # Positive control for the 422 tests below: same payload, minus the unknown field.
    res = api_client._client.post(PURCHASE, json={"user_id": str(funded_user), "product_id": product, "quantity": 1})
    assert res.status_code == 201
    assert Decimal(res.json()["total_amount"]) == Decimal("10.00")
    assert db_client.get_user_balance(funded_user) == START_BALANCE - Decimal("10.00")


@pytest.mark.functional
@pytest.mark.parametrize(
    "extra",
    [{"price": "0.01"}, {"total_amount": "0.01"}, {"qty": 3}],
    ids=["client_price", "client_total", "misspelled_quantity"],
)
def test_purchase_rejects_unknown_fields_and_changes_nothing(api_client, db_client, funded_user, product, extra):
    # Unknown fields used to be silently dropped: a client-supplied price was ignored without telling the caller,
    # and a misspelled quantity bought 1 unit instead of failing.
    res = api_client._client.post(
        PURCHASE, json={"user_id": str(funded_user), "product_id": product, "quantity": 1, **extra}
    )
    assert res.status_code == 422
    assert any(err["type"] == "extra_forbidden" for err in res.json()["detail"])
    _assert_unchanged(db_client, funded_user, product)


@pytest.mark.functional
def test_purchase_more_than_stock_returns_409_and_changes_nothing(api_client, db_client, funded_user, product):
    res = api_client._client.post(
        PURCHASE, json={"user_id": str(funded_user), "product_id": product, "quantity": START_STOCK + 1}
    )
    assert res.status_code == 409
    _assert_unchanged(db_client, funded_user, product)


@pytest.mark.functional
def test_purchase_of_unknown_product_returns_404(api_client, db_client, funded_user):
    res = api_client._client.post(PURCHASE, json={"user_id": str(funded_user), "product_id": f"missing-{uuid4()}"})
    assert res.status_code == 404
    assert db_client.get_user_balance(funded_user) == START_BALANCE


@pytest.mark.functional
def test_client_priced_orders_endpoint_is_gone(api_client, db_client, funded_user, product):
    # A real, funded user: if the old endpoint existed it would answer 201 and charge $0.01, so 404 can only mean it is gone.
    res = api_client._client.post(
        "/orders", json={"user_id": str(funded_user), "item_id": product, "quantity": 1, "price": "0.01"}
    )
    assert res.status_code == 404
    _assert_unchanged(db_client, funded_user, product)


@pytest.mark.functional
def test_duplicate_username_returns_409(api_client, factory, funded_user, db_client):
    with db_client.get_cursor() as cur:
        cur.execute("SELECT username FROM users WHERE user_id = %s;", (str(funded_user),))
        existing_username = cur.fetchone()["username"]

    dupe = factory.create_user_payload(username=existing_username)
    res = api_client._client.post("/users", json=dupe.model_dump(mode="json"))
    assert res.status_code == 409


@pytest.mark.functional
def test_purchase_by_unknown_user_returns_404_and_keeps_stock(api_client, db_client, product):
    res = api_client._client.post(PURCHASE, json={"user_id": str(uuid4()), "product_id": product})
    assert res.status_code == 404
    assert db_client.get_product_stock(product) == START_STOCK


@pytest.mark.functional
def test_purchase_with_non_uuid_user_id_returns_422(api_client, product):
    res = api_client._client.post(PURCHASE, json={"user_id": "not-a-uuid", "product_id": product})
    assert res.status_code == 422

"""Text that is not valid Unicode is a 422, not a 500.

JSON can carry half of a surrogate pair ("\\ud800"). It cannot be encoded as UTF-8, so it can be neither stored,
hashed nor repeated in a response. Bodies are sent as ASCII JSON because httpx cannot encode such text either.
"""
import json
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.functional

PURCHASE = "/api/v1/orders/purchase"
BAD = "bad\ud800text"
START_BALANCE = Decimal("100.00")
START_STOCK = 5


@pytest.fixture
def post(api_client):
    def _post(path: str, body: dict, headers: dict | None = None):
        return api_client._client.post(path, content=json.dumps(body), headers=headers)

    return _post


@pytest.fixture
def buyer(make_db_user) -> str:
    return make_db_user(str(START_BALANCE))


@pytest.fixture
def product(make_product) -> str:
    return make_product(price="10.00", stock=START_STOCK)


def _registration(**overrides) -> dict:
    name = f"t_{uuid4().hex}"
    return {"username": name, "email": f"{name}@engine.com", "password": TEST_PASSWORD, **overrides}


def _assert_rejected(res, *loc: str) -> None:
    assert res.status_code == 422, res.text
    errors = res.json()["detail"]
    assert [err["loc"] for err in errors] == [["body", *loc]]
    assert all(set(err) == {"loc", "msg", "type"} for err in errors)


def _assert_nothing_charged(db_client, user_id: str, product_id: str) -> None:
    assert db_client.get_user_balance(UUID(user_id)) == START_BALANCE
    assert db_client.get_product_stock(product_id) == START_STOCK
    with db_client.get_cursor() as cur:
        cur.execute("SELECT count(*) AS n FROM orders WHERE user_id = %s;", (user_id,))
        assert cur.fetchone()["n"] == 0


@pytest.mark.parametrize("field", ["username", "email", "password"])
def test_registration_rejects_invalid_unicode_and_creates_nothing(post, db_client, field):
    body = _registration()
    res = post("/users", {**body, field: BAD})
    _assert_rejected(res, field)
    with db_client.get_cursor() as cur:
        # At least one of the two is the valid value that was sent, so a created user would be found.
        cur.execute("SELECT count(*) AS n FROM users WHERE username = %s OR email = %s;", (body["username"], body["email"]))
        assert cur.fetchone()["n"] == 0


@pytest.mark.parametrize("field", ["username", "password"])
def test_login_rejects_invalid_unicode(post, field):
    _assert_rejected(post("/auth/token", {"username": "nobody", "password": TEST_PASSWORD, field: BAD}), field)


@pytest.mark.parametrize("where", ["product_id", "unknown_field_value", "unknown_field_name"])
def test_purchase_rejects_invalid_unicode_and_charges_nothing(post, db_client, auth_headers, buyer, product, where):
    # Built here, not in parametrize: Allure writes parameters to its report as UTF-8 and would crash on this text.
    # A field name that is not valid Unicode is reported against the body as a whole.
    extra, loc = {
        "product_id": ({"product_id": BAD}, ["product_id"]),
        "unknown_field_value": ({"note": BAD}, ["note"]),
        "unknown_field_name": ({BAD: 1}, []),
    }[where]
    res = post(PURCHASE, {"product_id": product, "quantity": 1, **extra}, auth_headers(buyer))
    _assert_rejected(res, *loc)
    _assert_nothing_charged(db_client, buyer, product)


def test_purchase_rejects_nan_quantity_and_charges_nothing(post, db_client, auth_headers, buyer, product):
    # Python's JSON parser accepts NaN, but a response cannot repeat it, so this failed in the same place.
    res = post(PURCHASE, {"product_id": product, "quantity": float("nan")}, auth_headers(buyer))
    _assert_rejected(res, "quantity")
    _assert_nothing_charged(db_client, buyer, product)


def test_validation_error_does_not_repeat_the_submitted_password(post):
    res = post("/users", _registration(password="shortpw"))
    _assert_rejected(res, "password")
    assert res.json()["detail"][0]["type"] == "string_too_short"
    assert "shortpw" not in res.text


def test_emoji_and_accents_register_and_log_in_positive_control(post, db_client, user_tracker):
    body = _registration(username=f"Zoë 😀 {uuid4().hex}", email=f"josé.{uuid4().hex}@engine.com", password="pässwörd 🔑")
    res = post("/users", body)
    assert res.status_code == 201, res.text
    user_tracker.append(UUID(res.json()["user_id"]))
    assert (res.json()["username"], res.json()["email"]) == (body["username"], body["email"])
    with db_client.get_cursor() as cur:
        cur.execute("SELECT username, email FROM users WHERE user_id = %s;", (res.json()["user_id"],))
        assert dict(cur.fetchone()) == {"username": body["username"], "email": body["email"]}

    login = {"username": body["username"], "password": body["password"]}
    assert post("/auth/token", login).status_code == 200
    assert post("/auth/token", {**login, "password": "passwörd 🔑"}).status_code == 401


def test_emoji_and_accents_in_product_id_positive_control(post, auth_headers, buyer):
    # Valid text for a product that does not exist: 404, not 422.
    res = post(PURCHASE, {"product_id": f"café-😀-{uuid4().hex}"}, auth_headers(buyer))
    assert res.status_code == 404

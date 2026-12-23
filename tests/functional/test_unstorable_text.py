"""Text that PostgreSQL cannot store is a 422, not a 500: over-long values and the NUL character."""
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from tests.conftest import TEST_PASSWORD

pytestmark = pytest.mark.functional

PURCHASE = "/api/v1/orders/purchase"
USERNAME_MAX = 100
EMAIL_MAX = 255


def _of_length(length: int, suffix: str = "") -> str:
    return uuid4().hex + "x" * (length - 32 - len(suffix)) + suffix


def _registration(**overrides) -> dict:
    name = f"t_{uuid4().hex}"
    return {"username": name, "email": f"{name}@engine.com", "password": TEST_PASSWORD, **overrides}


def _user_count(db_client, column: str, value: str) -> int:
    with db_client.get_cursor() as cur:
        cur.execute(f"SELECT count(*) AS n FROM users WHERE {column} = %s;", (value,))
        return cur.fetchone()["n"]


def _assert_rejected(res, field: str) -> None:
    assert res.status_code == 422, res.text
    assert [err["loc"] for err in res.json()["detail"]] == [["body", field]]


def test_registration_accepts_longest_username_and_email_positive_control(api_client, db_client, user_tracker):
    body = _registration(username=_of_length(USERNAME_MAX), email=_of_length(EMAIL_MAX, "@engine.com"))
    res = api_client._client.post("/users", json=body)
    assert res.status_code == 201, res.text
    user_tracker.append(UUID(res.json()["user_id"]))
    with db_client.get_cursor() as cur:
        cur.execute("SELECT username, email FROM users WHERE user_id = %s;", (res.json()["user_id"],))
        assert dict(cur.fetchone()) == {"username": body["username"], "email": body["email"]}


@pytest.mark.parametrize("field", ["username", "email"])
def test_registration_rejects_over_long_text_and_creates_nothing(api_client, db_client, field):
    too_long = {"username": _of_length(USERNAME_MAX + 1), "email": _of_length(EMAIL_MAX + 1, "@engine.com")}[field]
    body = _registration(**{field: too_long})
    _assert_rejected(api_client._client.post("/users", json=body), field)
    other = "email" if field == "username" else "username"
    assert _user_count(db_client, other, body[other]) == 0


@pytest.mark.parametrize("field", ["username", "email"])
def test_registration_rejects_nul_and_creates_nothing(api_client, db_client, field):
    body = _registration(**{field: f"nul\x00{uuid4().hex}@engine.com"})
    _assert_rejected(api_client._client.post("/users", json=body), field)
    other = "email" if field == "username" else "username"
    assert _user_count(db_client, other, body[other]) == 0


def test_login_rejects_nul_in_username(api_client):
    # Control: test_token_endpoint_rejects_bad_credentials sends an ordinary unknown username and gets 401.
    res = api_client._client.post("/auth/token", json={"username": "nul\x00name", "password": TEST_PASSWORD})
    _assert_rejected(res, "username")


def test_purchase_rejects_nul_in_product_id_and_charges_nothing(api_client, db_client, make_db_user, auth_headers):
    # Control: test_purchase_of_unknown_product_returns_404 sends an ordinary unknown product and gets 404.
    user_id = make_db_user("100.00")
    res = api_client._client.post(PURCHASE, json={"product_id": "nul\x00sku"}, headers=auth_headers(user_id))
    _assert_rejected(res, "product_id")
    assert db_client.get_user_balance(UUID(user_id)) == Decimal("100.00")

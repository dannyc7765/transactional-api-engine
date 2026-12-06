"""Bearer-token auth on /purchase: who is charged comes only from a valid token's sub claim."""
import os
import time
import uuid
from decimal import Decimal

import httpx
import jwt
import pytest

from tests.conftest import TEST_PASSWORD

BASE_URL = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
PURCHASE = "/api/v1/orders/purchase"
TOKEN = "/auth/token"

pytestmark = pytest.mark.functional


def _username(db_client, user_id: str) -> str:
    with db_client.get_cursor() as cur:
        cur.execute("SELECT username FROM users WHERE user_id = %s;", (user_id,))
        return cur.fetchone()["username"]


def _buy(product_id: str, headers: dict | None = None, **extra) -> httpx.Response:
    return httpx.post(f"{BASE_URL}{PURCHASE}", json={"product_id": product_id, **extra}, headers=headers or {}, timeout=5.0)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def buyer(make_db_user) -> str:
    return make_db_user("100.00")


@pytest.fixture
def item(make_product) -> str:
    return make_product(price="10.00", stock=5)


def _assert_nothing_charged(db_client, user_id: str, product_id: str) -> None:
    assert db_client.get_user_balance(uuid.UUID(user_id)) == Decimal("100.00")
    assert db_client.get_product_stock(product_id) == 5


# --- Token issuing -------------------------------------------------------------------------------


def test_token_endpoint_issues_token_whose_subject_is_the_user(db_client, buyer):
    res = httpx.post(f"{BASE_URL}{TOKEN}", json={"username": _username(db_client, buyer), "password": TEST_PASSWORD})

    assert res.status_code == 200
    body = res.json()
    assert body["token_type"] == "bearer"
    claims = jwt.decode(body["access_token"], os.environ["JWT_SECRET"], algorithms=["HS256"])
    assert claims["sub"] == buyer
    assert claims["exp"] > time.time()


def test_issued_token_can_purchase(db_client, buyer, item):
    token = httpx.post(
        f"{BASE_URL}{TOKEN}", json={"username": _username(db_client, buyer), "password": TEST_PASSWORD}
    ).json()["access_token"]

    assert _buy(item, _bearer(token)).status_code == 201
    assert db_client.get_user_balance(uuid.UUID(buyer)) == Decimal("90.00")


@pytest.mark.parametrize("which", ["wrong_password", "unknown_user"])
def test_token_endpoint_rejects_bad_credentials(db_client, buyer, which):
    username = _username(db_client, buyer) if which == "wrong_password" else f"nobody_{uuid.uuid4().hex[:8]}"
    res = httpx.post(f"{BASE_URL}{TOKEN}", json={"username": username, "password": "not-the-password"})
    assert res.status_code == 401
    assert "access_token" not in res.json()


# --- Rejected tokens: each pairs with the valid-token control below -------------------------------


def test_valid_token_purchase_positive_control(db_client, buyer, item, auth_headers):
    assert _buy(item, auth_headers(buyer)).status_code == 201
    assert db_client.get_user_balance(uuid.UUID(buyer)) == Decimal("90.00")


@pytest.mark.parametrize(
    "header",
    [None, "", "Bearer", "Bearer null", "Bearer malformed.token.signature", "Basic dXNlcjpwYXNz"],
    ids=["missing", "empty", "bearer_no_token", "bearer_null", "garbage_jwt", "basic_scheme"],
)
def test_missing_or_malformed_authorization_is_401(db_client, buyer, item, header):
    # The body names the victim; without a valid token nobody may be charged.
    res = _buy(item, {} if header is None else {"Authorization": header}, user_id=buyer)
    assert res.status_code == 401
    _assert_nothing_charged(db_client, buyer, item)


def test_expired_token_is_401(db_client, buyer, item, make_token):
    # Same secret and subject as the positive control; expiry is the only difference.
    res = _buy(item, _bearer(make_token(sub=buyer, exp=int(time.time()) - 60)), user_id=buyer)
    assert res.status_code == 401
    _assert_nothing_charged(db_client, buyer, item)


def test_token_signed_with_wrong_secret_is_401(db_client, buyer, item, make_token):
    res = _buy(item, _bearer(make_token(secret="x" * 40, sub=buyer)), user_id=buyer)
    assert res.status_code == 401
    _assert_nothing_charged(db_client, buyer, item)


def test_alg_none_token_is_401(db_client, buyer, item):
    forged = jwt.encode({"sub": buyer, "exp": int(time.time()) + 3600}, "", algorithm="none")
    res = _buy(item, _bearer(forged), user_id=buyer)
    assert res.status_code == 401
    _assert_nothing_charged(db_client, buyer, item)


@pytest.mark.parametrize("claims", [{"sub": None}, {"sub": "not-a-uuid"}], ids=["no_sub", "non_uuid_sub"])
def test_token_without_a_valid_subject_is_401(db_client, buyer, item, claims):
    payload = {"exp": int(time.time()) + 3600, **{k: v for k, v in claims.items() if v is not None}}
    token = jwt.encode(payload, os.environ["JWT_SECRET"], algorithm="HS256")
    res = _buy(item, _bearer(token), user_id=buyer)
    assert res.status_code == 401
    _assert_nothing_charged(db_client, buyer, item)


def test_token_for_deleted_user_is_404(item, make_token, db_client):
    res = _buy(item, _bearer(make_token(sub=str(uuid.uuid4()))))
    assert res.status_code == 404
    assert db_client.get_product_stock(item) == 5


# --- Cross-account spending ---------------------------------------------------------------------


def test_user_a_cannot_spend_user_b_wallet(db_client, make_db_user, item, auth_headers):
    user_a = make_db_user("100.00")
    user_b = make_db_user("100.00")

    # A authenticates as A but names B as the buyer in the body.
    res = _buy(item, auth_headers(user_a), user_id=user_b)

    assert res.status_code == 422
    assert db_client.get_user_balance(uuid.UUID(user_b)) == Decimal("100.00")
    assert db_client.get_user_balance(uuid.UUID(user_a)) == Decimal("100.00")
    assert db_client.get_product_stock(item) == 5


def test_purchase_charges_the_token_subject_only(db_client, make_db_user, item, auth_headers):
    user_a = make_db_user("100.00")
    user_b = make_db_user("100.00")

    res = _buy(item, auth_headers(user_a))

    assert res.status_code == 201
    assert db_client.get_user_balance(uuid.UUID(user_a)) == Decimal("90.00")
    assert db_client.get_user_balance(uuid.UUID(user_b)) == Decimal("100.00")
    assert str(db_client.get_order_by_id(uuid.UUID(res.json()["order_id"]))["user_id"]) == user_a


def test_demo_secure_endpoint_is_removed(auth_headers, buyer):
    res = httpx.get(f"{BASE_URL}/api/v1/secure/data", headers=auth_headers(buyer), timeout=5.0)
    assert res.status_code == 404

import time
import jwt
import uuid
import os
from typing import Generator
import pytest
from src.client.api_client import ApiClient
from src.database.db_client import DatabaseClient
from src.utils.factories import DataFactory


@pytest.fixture(scope="session")
def api_client() -> Generator[ApiClient, None, None]:
    base_url = os.getenv("API_BASE_URL", "http://127.0.0.1:8000")
    client = ApiClient(base_url=base_url)
    yield client
    client.close()


@pytest.fixture(scope="session")
def db_client() -> Generator[DatabaseClient, None, None]:
    db = DatabaseClient()
    yield db
    db.close()


@pytest.fixture
def entity_tracker(db_client: DatabaseClient) -> Generator[dict, None, None]:
    tracker = {"orders": [], "users": []}
    yield tracker
    # Delete orders first to satisfy foreign key constraints
    for order_id in reversed(tracker["orders"]):
        try:
            db_client.delete_order(order_id)
        except Exception:
            pass

    for user_id in reversed(tracker["users"]):
        try:
            db_client.delete_user(user_id)
        except Exception:
            pass


@pytest.fixture
def user_tracker(entity_tracker: dict) -> list:
    return entity_tracker["users"]


@pytest.fixture
def order_tracker(entity_tracker: dict) -> list:
    return entity_tracker["orders"]


@pytest.fixture
def factory() -> DataFactory:
    return DataFactory()


@pytest.fixture
def make_token():
    default_secret = os.environ["JWT_SECRET"]

    def _make(secret: str | None = None, **claims) -> str:
        payload = {"sub": "test-user", "exp": int(time.time()) + 3600, **claims}
        return jwt.encode(payload, secret or default_secret, algorithm="HS256")

    return _make

TEST_PASSWORD = "correct-horse-battery"


@pytest.fixture
def make_db_user(api_client: ApiClient, db_client: DatabaseClient):
    """Register a user through POST /users with a known password and starting balance. Deleted on teardown."""
    created: list[str] = []

    def _make(balance: str = "100.00", password: str = TEST_PASSWORD) -> str:
        name = f"w_{uuid.uuid4().hex[:12]}"
        res = api_client._client.post(
            "/users",
            json={"username": name, "email": f"{name}@engine.com", "initial_deposit": balance, "password": password},
        )
        assert res.status_code == 201, res.text
        user_id = res.json()["user_id"]
        created.append(user_id)
        return user_id

    yield _make

    with db_client.get_connection() as conn:
        with conn.cursor() as cur:
            for user_id in created:
                cur.execute("DELETE FROM orders WHERE user_id = %s;", (user_id,))
                cur.execute("DELETE FROM users WHERE user_id = %s;", (user_id,))
        conn.commit()


@pytest.fixture
def auth_headers(make_token):
    """Bearer headers for a user, signed with the API's secret."""

    def _headers(user_id: str) -> dict:
        return {"Authorization": f"Bearer {make_token(sub=str(user_id))}"}

    return _headers


@pytest.fixture
def make_product(db_client: DatabaseClient):
    """Create a product owned by this test, with a chosen price and stock. Deleted, with its orders, on teardown."""
    created: list[str] = []

    def _make(price: str = "10.00", stock: int = 1) -> str:
        product_id = f"test-{uuid.uuid4()}"
        with db_client.get_connection() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (product_id, name, price, stock) VALUES (%s, %s, %s, %s);",
                    (product_id, f"Test product {product_id[-8:]}", price, stock),
                )
            conn.commit()
        created.append(product_id)
        return product_id

    yield _make

    with db_client.get_connection() as conn:
        with conn.cursor() as cur:
            for product_id in created:
                cur.execute("DELETE FROM orders WHERE item_id = %s;", (product_id,))
                cur.execute("DELETE FROM products WHERE product_id = %s;", (product_id,))
        conn.commit()


@pytest.fixture
def limited_item(make_product) -> str:
    """A $10.00 product with exactly one unit in stock."""
    return make_product(price="10.00", stock=1)


def pytest_collection_modifyitems(items):
    """Tag every test by its directory so `pytest -m concurrency` works and Allure groups by suite."""
    for item in items:
        for suite in ("concurrency", "contract", "functional"):
            if item.nodeid.startswith(f"tests/{suite}/"):
                if item.get_closest_marker(suite) is None:
                    item.add_marker(getattr(pytest.mark, suite))
                item.add_marker(pytest.mark.allure_label(suite.capitalize(), label_type="feature"))
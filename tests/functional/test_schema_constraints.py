"""The database enforces money and referential rules itself, independent of the API."""
import uuid

import psycopg2
import pytest


def _insert_product(db_client, price: str) -> None:
    product_id = f"test-{uuid.uuid4()}"
    with db_client.get_connection() as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO products (product_id, name, price, stock) VALUES (%s, 'x', %s, 1);",
                    (product_id, price),
                )
            conn.commit()
        finally:
            # Clean up if the insert was (wrongly) accepted.
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute("DELETE FROM products WHERE product_id = %s;", (product_id,))
            conn.commit()


@pytest.mark.functional
@pytest.mark.parametrize("price", ["-5.00", "0.00"], ids=["negative_price", "zero_price"])
def test_database_rejects_non_positive_product_price(db_client, price):
    with pytest.raises(psycopg2.errors.CheckViolation):
        _insert_product(db_client, price)


@pytest.mark.functional
def test_database_accepts_positive_product_price(db_client):
    # Positive control: same insert, valid price.
    _insert_product(db_client, "0.01")


@pytest.mark.functional
def test_database_rejects_order_for_unknown_product(db_client, make_db_user):
    user_id = make_db_user("100.00")
    with db_client.get_connection() as conn:
        with pytest.raises(psycopg2.errors.ForeignKeyViolation):
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO orders (order_id, user_id, item_id, quantity, total_amount, status) "
                    "VALUES (%s, %s, %s, 1, 1.00, 'CONFIRMED');",
                    (str(uuid.uuid4()), user_id, f"missing-{uuid.uuid4()}"),
                )
        conn.rollback()

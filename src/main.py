import json
import os
from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg2
from fastapi import Depends, FastAPI, Header, HTTPException, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from src.auth import DUMMY_HASH, TOKEN_TTL_SECONDS, create_access_token, hash_password, verify_password
from src.models.order import OrderStatus, PurchaseResponse
from src.models.product import PurchaseRequest
from src.models.user import TokenRequest, TokenResponse, UserCreateRequest, UserResponse
from src.rate_limit import limit_purchases

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "5439"))
DB_NAME = os.getenv("DB_NAME", "engine_db")
DB_USER = os.getenv("DB_USER", "test_user")
DB_PASSWORD = os.getenv("DB_PASSWORD", "test_password")

_pool: ThreadedConnectionPool | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _pool
    _pool = ThreadedConnectionPool(
        minconn=2, maxconn=40,
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME, user=DB_USER, password=DB_PASSWORD,
    )
    yield
    _pool.closeall()


app = FastAPI(title="Transactional API Engine", lifespan=lifespan)


@contextmanager
def db_conn():
    """Borrow a pooled connection; commit on success, roll back on any error, always return it.

    If the server dropped the connection, Postgres has already rolled the transaction back; the dead
    connection is closed instead of being returned to the pool.
    """
    conn = _pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        if not conn.closed:
            conn.rollback()
        raise
    finally:
        _pool.putconn(conn, close=bool(conn.closed))


@app.exception_handler(psycopg2.OperationalError)
@app.exception_handler(psycopg2.InterfaceError)
async def database_unavailable(request, exc):
    # The transaction did not commit, so nothing was charged; the client can retry (with the same Idempotency-Key).
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"detail": "Database unavailable, nothing was charged; retry"},
        headers={"Retry-After": "1"},
    )


@app.exception_handler(RequestValidationError)
async def invalid_request(request, exc):
    # FastAPI's default repeats the submitted input, which can be a password or a value that cannot be encoded.
    # json.dumps escapes non-ASCII text, so no text in an error can break the response.
    errors = [{"loc": err["loc"], "msg": err["msg"], "type": err["type"]} for err in exc.errors()]
    return Response(
        content=json.dumps({"detail": errors}),
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        media_type="application/json",
    )


@app.post("/users", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(payload: UserCreateRequest):
    user_id = uuid4()
    deposit = payload.initial_deposit
    try:
        with db_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO users (user_id, username, email, password_hash, wallet_balance) VALUES (%s, %s, %s, %s, %s);",
                (str(user_id), payload.username, payload.email, hash_password(payload.password), deposit),
            )
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username or email already exists")
    return UserResponse(user_id=user_id, username=payload.username, email=payload.email, wallet_balance=deposit)


@app.post("/auth/token", response_model=TokenResponse)
def issue_token(payload: TokenRequest):
    with db_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT user_id, password_hash FROM users WHERE username = %s;", (payload.username,))
        user = cur.fetchone()
    # Always run one hash comparison so an unknown username is not faster than a wrong password.
    password_ok = verify_password(payload.password, user["password_hash"] if user else DUMMY_HASH)
    if not user or not password_ok:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return TokenResponse(access_token=create_access_token(user["user_id"]), expires_in=TOKEN_TTL_SECONDS)


@app.post("/api/v1/orders/purchase", response_model=PurchaseResponse, status_code=status.HTTP_201_CREATED)
def purchase_product(
    request: PurchaseRequest,
    user_id: UUID = Depends(limit_purchases),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=255),
):
    with db_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Lock order is always user -> product. Consistent ordering is what prevents deadlocks.
        cur.execute("SELECT wallet_balance FROM users WHERE user_id = %s FOR NO KEY UPDATE;", (str(user_id),))
        user = cur.fetchone()
        if not user:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        # Requests from one user are serialized by the user row lock above, so a retry always sees
        # the committed original. UNIQUE (user_id, idempotency_key) is the backstop.
        if idempotency_key is not None:
            cur.execute(
                "SELECT order_id, item_id, quantity, total_amount, status FROM orders "
                "WHERE user_id = %s AND idempotency_key = %s;",
                (str(user_id), idempotency_key),
            )
            original = cur.fetchone()
            if original:
                if (original["item_id"], original["quantity"]) != (request.product_id, request.quantity):
                    raise HTTPException(
                        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                        detail="Idempotency-Key was already used with a different request",
                    )
                return PurchaseResponse(
                    order_id=original["order_id"], product_id=original["item_id"], quantity=original["quantity"],
                    total_amount=original["total_amount"], status=OrderStatus(original["status"]),
                )

        cur.execute("SELECT stock, price FROM products WHERE product_id = %s FOR NO KEY UPDATE;", (request.product_id,))
        product = cur.fetchone()
        if not product:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        if product["stock"] < request.quantity:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Insufficient stock")
        # Price comes only from the locked product row; the client never supplies it.
        total_amount = (product["price"] * request.quantity).quantize(Decimal("0.01"))
        if user["wallet_balance"] < total_amount:
            raise HTTPException(status_code=status.HTTP_402_PAYMENT_REQUIRED, detail="Insufficient funds")

        cur.execute(
            "UPDATE users SET wallet_balance = wallet_balance - %s WHERE user_id = %s;",
            (total_amount, str(user_id)),
        )
        cur.execute(
            "UPDATE products SET stock = stock - %s WHERE product_id = %s;",
            (request.quantity, request.product_id),
        )
        order_id = uuid4()
        cur.execute(
            "INSERT INTO orders (order_id, user_id, item_id, quantity, total_amount, status, idempotency_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s);",
            (str(order_id), str(user_id), request.product_id, request.quantity, total_amount,
             OrderStatus.CONFIRMED.value, idempotency_key),
        )
    return PurchaseResponse(
        order_id=order_id, product_id=request.product_id, quantity=request.quantity,
        total_amount=total_amount, status=OrderStatus.CONFIRMED,
    )

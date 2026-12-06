import asyncio
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal
from uuid import UUID, uuid4

import psycopg2
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from src.auth import DUMMY_HASH, TOKEN_TTL_SECONDS, create_access_token, current_user_id, hash_password, verify_password
from src.models.order import OrderStatus, PurchaseResponse
from src.models.product import PurchaseRequest
from src.models.user import TokenRequest, TokenResponse, UserCreateRequest, UserResponse

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "5439"))
DB_NAME = os.getenv("DB_NAME", "engine_db")
DB_USER = os.getenv("DB_USER", "test_user")
DB_PASSWORD = os.getenv("DB_PASSWORD", "test_password")

RATE_LIMIT_STORE = defaultdict(list)
RATE_LIMIT_CAPACITY = 30
RATE_LIMIT_WINDOW = 2.0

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
    """Borrow a pooled connection; commit on success, roll back on any error, always return it."""
    conn = _pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        _pool.putconn(conn)


@app.middleware("http")
async def rate_limiting_middleware(request: Request, call_next):
    if request.url.path.startswith("/api/v1/limited"):
        client_ip = request.client.host if request.client else "unknown"
        now = time.time()
        RATE_LIMIT_STORE[client_ip] = [ts for ts in RATE_LIMIT_STORE[client_ip] if now - ts < RATE_LIMIT_WINDOW]

        if len(RATE_LIMIT_STORE[client_ip]) >= RATE_LIMIT_CAPACITY:
            return JSONResponse(status_code=status.HTTP_429_TOO_MANY_REQUESTS, content={"detail": "Rate limit exceeded"})
        RATE_LIMIT_STORE[client_ip].append(now)

    return await call_next(request)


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
def purchase_product(request: PurchaseRequest, user_id: UUID = Depends(current_user_id)):
    with db_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Lock order is always user -> product. Consistent ordering is what prevents deadlocks.
        cur.execute("SELECT wallet_balance FROM users WHERE user_id = %s FOR UPDATE;", (str(user_id),))
        user = cur.fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")

        cur.execute("SELECT stock, price FROM products WHERE product_id = %s FOR UPDATE;", (request.product_id,))
        product = cur.fetchone()
        if not product:
            raise HTTPException(status_code=404, detail="Product not found")
        if product["stock"] < request.quantity:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Insufficient stock")
        # Price comes only from the locked product row; the client never supplies it.
        total_amount = (product["price"] * request.quantity).quantize(Decimal("0.01"))
        if user["wallet_balance"] < total_amount:
            raise HTTPException(status_code=400, detail="Insufficient funds")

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
            "INSERT INTO orders (order_id, user_id, item_id, quantity, total_amount, status) VALUES (%s, %s, %s, %s, %s, %s);",
            (str(order_id), str(user_id), request.product_id, request.quantity, total_amount, OrderStatus.CONFIRMED.value),
        )
    return PurchaseResponse(
        order_id=order_id, product_id=request.product_id, quantity=request.quantity,
        total_amount=total_amount, status=OrderStatus.CONFIRMED,
    )


@app.get("/api/v1/limited/resource")
def rate_limited_endpoint():
    return {"message": "Success within quota"}


@app.get("/api/v1/chaos/delay")
async def delayed_endpoint():
    await asyncio.sleep(2.0)
    return {"status": "delayed_ok"}
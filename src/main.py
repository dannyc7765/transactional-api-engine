import asyncio
import os
import time
from collections import defaultdict
from contextlib import asynccontextmanager, contextmanager
from decimal import Decimal
from uuid import uuid4

import jwt
import psycopg2
from fastapi import FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from psycopg2.extras import RealDictCursor
from psycopg2.pool import ThreadedConnectionPool

from src.models.order import OrderStatus, PurchaseResponse
from src.models.product import PurchaseRequest
from src.models.user import UserCreateRequest, UserResponse

DB_HOST = os.getenv("DB_HOST", "127.0.0.1")
DB_PORT = int(os.getenv("DB_PORT", "5439"))
DB_NAME = os.getenv("DB_NAME", "engine_db")
DB_USER = os.getenv("DB_USER", "test_user")
DB_PASSWORD = os.getenv("DB_PASSWORD", "test_password")

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALGORITHM = "HS256"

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
                "INSERT INTO users (user_id, username, email, wallet_balance) VALUES (%s, %s, %s, %s);",
                (str(user_id), payload.username, payload.email, deposit),
            )
    except psycopg2.errors.UniqueViolation:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Username or email already exists")
    return UserResponse(user_id=user_id, username=payload.username, email=payload.email, wallet_balance=deposit)


@app.post("/api/v1/orders/purchase", response_model=PurchaseResponse, status_code=status.HTTP_201_CREATED)
def purchase_product(request: PurchaseRequest):
    with db_conn() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        # Lock order is always user -> product. Consistent ordering is what prevents deadlocks.
        cur.execute("SELECT wallet_balance FROM users WHERE user_id = %s FOR UPDATE;", (str(request.user_id),))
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
            (total_amount, str(request.user_id)),
        )
        cur.execute(
            "UPDATE products SET stock = stock - %s WHERE product_id = %s;",
            (request.quantity, request.product_id),
        )
        order_id = uuid4()
        cur.execute(
            "INSERT INTO orders (order_id, user_id, item_id, quantity, total_amount, status) VALUES (%s, %s, %s, %s, %s, %s);",
            (str(order_id), str(request.user_id), request.product_id, request.quantity, total_amount, OrderStatus.CONFIRMED.value),
        )
    return PurchaseResponse(
        order_id=order_id, product_id=request.product_id, quantity=request.quantity,
        total_amount=total_amount, status=OrderStatus.CONFIRMED,
    )


@app.get("/api/v1/limited/resource")
def rate_limited_endpoint():
    return {"message": "Success within quota"}


@app.get("/api/v1/secure/data")
def secure_endpoint(authorization: str | None = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing or malformed Authorization header")
    token = authorization.split(" ")[1].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Empty token")
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return {"data": "classified", "user": payload.get("sub")}
    except jwt.PyJWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired token")


@app.get("/api/v1/chaos/delay")
async def delayed_endpoint():
    await asyncio.sleep(2.0)
    return {"status": "delayed_ok"}
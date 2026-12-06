"""In-process sliding-window rate limiter for purchases, keyed by authenticated user id."""
import os
import threading
import time
from collections import defaultdict, deque
from uuid import UUID

from fastapi import Depends, HTTPException, status

from src.auth import current_user_id

PURCHASE_LIMIT = int(os.getenv("RATE_LIMIT_PURCHASES", "20"))
WINDOW_SECONDS = float(os.getenv("RATE_LIMIT_WINDOW_SECONDS", "10"))

_hits: dict[UUID, deque[float]] = defaultdict(deque)
_lock = threading.Lock()


def limit_purchases(user_id: UUID = Depends(current_user_id)) -> UUID:
    """FastAPI dependency: authenticates, then admits at most PURCHASE_LIMIT purchases per user per window."""
    now = time.monotonic()
    with _lock:
        hits = _hits[user_id]
        while hits and now - hits[0] >= WINDOW_SECONDS:
            hits.popleft()
        if len(hits) >= PURCHASE_LIMIT:
            retry_after = max(1, int(WINDOW_SECONDS - (now - hits[0])) + 1)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Purchase rate limit exceeded",
                headers={"Retry-After": str(retry_after)},
            )
        hits.append(now)
    return user_id

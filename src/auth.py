"""Password hashing and bearer-token (JWT) handling."""
import hashlib
import hmac
import os
import time
from uuid import UUID

import jwt
from fastapi import Header, HTTPException, status

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ALGORITHM = "HS256"
TOKEN_TTL_SECONDS = int(os.getenv("TOKEN_TTL_SECONDS", "900"))

# scrypt parameters (RFC 7914 interactive-login profile).
_SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **_SCRYPT)
    return hmac.compare_digest(digest, bytes.fromhex(digest_hex))


# Compared against when the username does not exist, so a miss costs the same as a wrong password.
DUMMY_HASH = hash_password("dummy-password-for-timing")


def create_access_token(user_id: UUID) -> str:
    now = int(time.time())
    return jwt.encode(
        {"sub": str(user_id), "iat": now, "exp": now + TOKEN_TTL_SECONDS}, JWT_SECRET, algorithm=JWT_ALGORITHM
    )


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED, detail=detail, headers={"WWW-Authenticate": "Bearer"}
    )


def current_user_id(authorization: str | None = Header(default=None)) -> UUID:
    """FastAPI dependency: the authenticated user's id, from a valid bearer token's sub claim."""
    scheme, _, token = (authorization or "").partition(" ")
    token = token.strip()
    if scheme != "Bearer" or not token:
        raise _unauthorized("Missing or malformed Authorization header")
    try:
        # algorithms is pinned, so alg=none and algorithm-confusion tokens are rejected.
        claims = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"require": ["exp", "sub"]})
        return UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, TypeError):
        raise _unauthorized("Invalid or expired token")

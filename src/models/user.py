from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

class UserCreateRequest(BaseModel):
    username: str
    email: str
    initial_deposit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    password: str = Field(min_length=8, max_length=128)

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID | str
    username: str
    email: str
    wallet_balance: Decimal


class TokenRequest(BaseModel):
    username: str
    password: str

    model_config = ConfigDict(extra="forbid")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int

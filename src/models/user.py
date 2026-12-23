from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

from src.models.text import StorableText, Utf8Text

class UserCreateRequest(BaseModel):
    # Lengths match the columns in init.sql.
    username: StorableText = Field(max_length=100)
    email: StorableText = Field(max_length=255)
    initial_deposit: Decimal = Field(default=Decimal("0"), ge=0, max_digits=12, decimal_places=2)
    password: str = Field(min_length=8, max_length=128)

class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: UUID | str
    username: str
    email: str
    wallet_balance: Decimal


class TokenRequest(BaseModel):
    username: StorableText
    password: Utf8Text

    model_config = ConfigDict(extra="forbid")


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int

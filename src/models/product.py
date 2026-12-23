from decimal import Decimal
from uuid import UUID
from pydantic import BaseModel, ConfigDict, Field

from src.models.text import StorableText


class ProductResponse(BaseModel):
    product_id: UUID | str
    name: str
    stock: int
    price: Decimal

    model_config = ConfigDict(from_attributes=True)


class PurchaseRequest(BaseModel):
    product_id: StorableText = Field(min_length=1, max_length=100)
    quantity: int = Field(default=1, gt=0, le=1000)

    model_config = ConfigDict(extra="forbid")
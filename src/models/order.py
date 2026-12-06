from decimal import Decimal
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class OrderStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    CANCELLED = "CANCELLED"


class OrderResponse(BaseModel):
    order_id: UUID
    user_id: UUID
    item_id: str
    quantity: int
    total_amount: Decimal
    status: OrderStatus

    model_config = ConfigDict(extra="forbid")


class PurchaseResponse(BaseModel):
    order_id: UUID
    product_id: str
    quantity: int
    total_amount: Decimal
    status: OrderStatus

    model_config = ConfigDict(extra="forbid")

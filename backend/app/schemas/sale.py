from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

SaleStatus = Literal["completed", "cancelled", "voided", "refunded"]
MovementType = Literal[
    "opening_stock",
    "purchase",
    "stock_in",
    "sale",
    "return",
    "sale_return",
    "damage",
    "loss",
    "adjustment",
    "adjustment_in",
    "adjustment_out",
]

MAX_DECIMAL_12_2 = Decimal("9999999999.99")


class SaleItemCreate(BaseModel):
    """Input schema for a single sale line item.

    Line totals are always calculated on the backend using Decimal arithmetic.
    """

    product_id: UUID = Field(
        description="UUID of an active product belonging to the authenticated business."
    )
    quantity: Decimal = Field(
        gt=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Strictly positive quantity to sell (max 2 decimal places).",
    )
    unit_price: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description=(
            "Optional unit selling price. Defaults to the product's configured "
            "selling_price when omitted."
        ),
    )


class SaleCreate(BaseModel):
    """Input schema for creating a sale.

    Monetary totals (line_total, subtotal, total_amount) are never accepted from
    clients and are always calculated authoritatively on the backend.
    """

    store_id: UUID | None = Field(
        default=None,
        description=(
            "Store UUID belonging to the authenticated business. Optional only when "
            "the business has exactly one active store."
        ),
    )
    invoice_number: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description=(
            "Optional unique invoice number per business. Auto-generated when omitted."
        ),
    )
    discount: Decimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Optional sale-level discount amount (must not exceed subtotal).",
    )
    tax: Decimal = Field(
        default=Decimal("0.00"),
        ge=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Optional sale-level tax amount.",
    )
    sold_at: datetime | None = Field(
        default=None,
        description="Optional timestamp when the sale occurred (defaults to current UTC time).",
    )
    items: list[SaleItemCreate] = Field(
        min_length=1,
        max_length=200,
        description="One or more product line items to include in the sale.",
    )

    @field_validator("invoice_number")
    @classmethod
    def strip_invoice_number(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("invoice_number must not be blank")
        return stripped


class SaleCancelRequest(BaseModel):
    """Optional request body when cancelling a completed sale."""

    reason: str | None = Field(
        default=None,
        max_length=500,
        description="Optional reason for cancelling the sale.",
    )

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class SaleItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    sale_id: UUID
    product_id: UUID
    product_sku: str | None = None
    product_name: str | None = None
    quantity: Decimal
    unit_price: Decimal
    line_total: Decimal
    created_at: datetime


class InventoryMovementResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    store_id: UUID
    product_id: UUID
    movement_type: MovementType
    quantity: Decimal
    reference: str | None
    reference_type: str | None
    reference_id: UUID | None
    notes: str | None
    created_by: UUID | None = None
    created_at: datetime


class SaleResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    store_id: UUID
    invoice_number: str | None
    receipt_number: str | None
    subtotal: Decimal
    discount: Decimal
    tax: Decimal
    total_amount: Decimal
    status: SaleStatus
    sold_at: datetime
    cancelled_at: datetime | None
    cancel_reason: str | None
    created_at: datetime
    items: list[SaleItemResponse] = Field(default_factory=list)


class SaleDetailResponse(SaleResponse):
    """Detailed sale response including its auditable inventory ledger movements."""

    movements: list[InventoryMovementResponse] = Field(default_factory=list)


class SaleListResponse(BaseModel):
    """Paginated list of sales for the authenticated business."""

    items: list[SaleResponse]
    total: int
    skip: int
    limit: int


class ErrorResponse(BaseModel):
    detail: str

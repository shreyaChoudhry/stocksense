from datetime import datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_DECIMAL_12_2 = Decimal("9999999999.99")

InventoryMovementType = Literal[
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

AdjustmentMovementType = Literal[
    "adjustment_in",
    "adjustment_out",
    "damage",
    "loss",
]

StockStatus = Literal["healthy", "low_stock", "out_of_stock"]


def _strip_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


class OpeningStockRequest(BaseModel):
    """Set initial opening stock for a product in a store.

    Opening stock can only be recorded once per (business, store, product).
    """

    product_id: UUID = Field(description="UUID of a product belonging to the business.")
    store_id: UUID | None = Field(
        default=None,
        description="Store UUID. Optional only when the business has a single active store.",
    )
    quantity: Decimal = Field(
        gt=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Strictly positive opening stock quantity.",
    )
    low_stock_threshold: Decimal | None = Field(
        default=None,
        ge=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Optional per-product low-stock threshold to configure on the product.",
    )
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("reference", "notes")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class StockInRequest(BaseModel):
    """Record received stock (supplier delivery, purchase receipt, or restock)."""

    product_id: UUID = Field(description="UUID of a product belonging to the business.")
    store_id: UUID | None = Field(
        default=None,
        description="Store UUID. Optional only when the business has a single active store.",
    )
    quantity: Decimal = Field(
        gt=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Strictly positive quantity received.",
    )
    reference_type: str | None = Field(
        default="stock_in",
        max_length=50,
        description="Optional source type (e.g. purchase_order, supplier_delivery, stock_in).",
    )
    reference_id: UUID | None = Field(
        default=None,
        description="Optional UUID of the related document or purchase record.",
    )
    reference: str | None = Field(
        default=None,
        max_length=100,
        description="Optional human-readable reference (e.g. PO number).",
    )
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("reference_type", "reference", "notes")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class StockAdjustmentRequest(BaseModel):
    """Record a manual inventory adjustment, damage, or loss.

    Always supply a positive quantity; the backend applies the sign based on
    movement_type and rejects outbound changes that would make stock negative.
    """

    product_id: UUID = Field(description="UUID of a product belonging to the business.")
    store_id: UUID | None = Field(
        default=None,
        description="Store UUID. Optional only when the business has a single active store.",
    )
    movement_type: AdjustmentMovementType = Field(
        description=(
            "Adjustment direction: `adjustment_in` increases stock; "
            "`adjustment_out`, `damage`, and `loss` decrease stock."
        )
    )
    quantity: Decimal = Field(
        gt=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Strictly positive magnitude; backend applies the appropriate sign.",
    )
    reference: str | None = Field(default=None, max_length=100)
    notes: str = Field(
        min_length=1,
        max_length=1000,
        description="Required reason/notes explaining the stock adjustment, damage, or loss.",
    )

    @field_validator("reference")
    @classmethod
    def clean_optional(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)

    @field_validator("notes")
    @classmethod
    def clean_notes(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("notes must not be blank")
        return stripped


class SaleReturnRequest(BaseModel):
    """Record a customer sale return.

    Inventory increases strictly when `restocked` is true. When `sale_id` is
    provided, the backend verifies the sale belongs to the business and prevents
    returning more units than were originally sold for that product.
    """

    product_id: UUID = Field(description="UUID of the returned product.")
    store_id: UUID | None = Field(
        default=None,
        description="Store UUID. Optional only when the business has a single active store.",
    )
    sale_id: UUID | None = Field(
        default=None,
        description="Optional originating sale UUID belonging to the same business.",
    )
    quantity: Decimal = Field(
        gt=Decimal("0"),
        le=MAX_DECIMAL_12_2,
        max_digits=12,
        decimal_places=2,
        description="Strictly positive quantity returned.",
    )
    restocked: bool = Field(
        default=True,
        description="Stock increases ONLY when physically restocked into sellable inventory.",
    )
    reference: str | None = Field(default=None, max_length=100)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("reference", "notes")
    @classmethod
    def clean_text(cls, value: str | None) -> str | None:
        return _strip_optional_text(value)


class InventoryMovementDetail(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    business_id: UUID
    store_id: UUID
    product_id: UUID
    product_sku: str | None = None
    product_name: str | None = None
    movement_type: InventoryMovementType
    quantity: Decimal
    reference: str | None
    reference_type: str | None
    reference_id: UUID | None
    notes: str | None
    created_by: UUID | None
    created_at: datetime


class InventoryMutationResponse(BaseModel):
    """Result of an inventory movement operation with updated stock balance."""

    movement: InventoryMovementDetail | None
    product_id: UUID
    store_id: UUID
    product_sku: str
    product_name: str
    current_stock: Decimal
    restocked: bool | None = None
    message: str


class InventoryBalanceResponse(BaseModel):
    product_id: UUID
    sku: str
    name: str
    category: str | None
    unit: str
    is_active: bool
    store_id: UUID | None
    current_stock: Decimal
    low_stock_threshold: Decimal | None
    effective_threshold: Decimal
    stock_status: StockStatus
    last_movement_at: datetime | None


class InventoryListResponse(BaseModel):
    items: list[InventoryBalanceResponse]
    total: int
    skip: int
    limit: int


class InventoryHistoryResponse(BaseModel):
    product_id: UUID
    sku: str
    name: str
    store_id: UUID | None
    current_stock: Decimal
    items: list[InventoryMovementDetail]
    total: int
    skip: int
    limit: int


class LowStockListResponse(BaseModel):
    default_threshold: Decimal
    store_id: UUID | None
    items: list[InventoryBalanceResponse]
    total: int
    skip: int
    limit: int


class ErrorResponse(BaseModel):
    detail: str

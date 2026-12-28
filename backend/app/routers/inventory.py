from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.schemas.inventory import (
    ErrorResponse,
    InventoryBalanceResponse,
    InventoryHistoryResponse,
    InventoryListResponse,
    InventoryMovementType,
    InventoryMutationResponse,
    LowStockListResponse,
    OpeningStockRequest,
    SaleReturnRequest,
    StockAdjustmentRequest,
    StockInRequest,
)
from app.services import inventory as inventory_service
from app.tenancy import get_current_business, get_db

router = APIRouter(prefix="/inventory", tags=["Inventory"])


@router.post(
    "/opening-stock",
    response_model=InventoryMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Set opening stock for a product in a store",
    description=(
        "Records initial opening stock in the inventory ledger. Protected by a "
        "partial unique index so opening stock can be set only once per "
        "(business, store, product). Supports optional `Idempotency-Key` header "
        "and optional per-product `low_stock_threshold`."
    ),
    responses={
        200: {"description": "Idempotent replay of a previously recorded opening stock"},
        400: {"model": ErrorResponse, "description": "Invalid store, inactive product, or invalid header"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product not found in this business"},
        409: {"model": ErrorResponse, "description": "Opening stock already set or idempotency key mismatch"},
        422: {"description": "Validation error"},
    },
)
def set_opening_stock_endpoint(
    payload: OpeningStockRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    result, is_replay = inventory_service.record_opening_stock(
        db=db,
        business_id=UUID(business["business_id"]),
        user_id=UUID(business["user_id"]),
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return result


@router.post(
    "/stock-in",
    response_model=InventoryMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record received stock (stock-in)",
    description=(
        "Increases sellable stock for a product by recording a positive `stock_in` "
        "movement in the inventory ledger inside a locked database transaction."
    ),
    responses={
        200: {"description": "Idempotent replay of a previously recorded stock-in movement"},
        400: {"model": ErrorResponse, "description": "Invalid store, inactive product, or invalid header"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product not found in this business"},
        409: {"model": ErrorResponse, "description": "Idempotency key payload mismatch"},
        422: {"description": "Validation error"},
    },
)
def stock_in_endpoint(
    payload: StockInRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    result, is_replay = inventory_service.record_stock_in(
        db=db,
        business_id=UUID(business["business_id"]),
        user_id=UUID(business["user_id"]),
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return result


@router.post(
    "/adjustments",
    response_model=InventoryMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record stock adjustment, damage, or loss",
    description=(
        "Records manual inventory corrections (`adjustment_in`, `adjustment_out`, "
        "`damage`, or `loss`). Always pass a positive `quantity`; outbound movement "
        "types automatically deduct stock and reject changes that would cause negative stock."
    ),
    responses={
        200: {"description": "Idempotent replay of a previously recorded adjustment"},
        400: {"model": ErrorResponse, "description": "Invalid store or invalid header"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product not found in this business"},
        409: {"model": ErrorResponse, "description": "Insufficient stock or idempotency key mismatch"},
        422: {"description": "Validation error"},
    },
)
def adjustment_endpoint(
    payload: StockAdjustmentRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    result, is_replay = inventory_service.record_adjustment(
        db=db,
        business_id=UUID(business["business_id"]),
        user_id=UUID(business["user_id"]),
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return result


@router.post(
    "/returns",
    response_model=InventoryMutationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Record customer sale return",
    description=(
        "Records a customer sale return. Inventory increases ONLY when `restocked` is "
        "`true`. When `sale_id` is supplied, validates the sale belongs to the business, "
        "is not cancelled, and prevents returning more units than originally sold."
    ),
    responses={
        200: {"description": "Idempotent replay of a previously recorded restocked return"},
        400: {"model": ErrorResponse, "description": "Invalid store or product not in referenced sale"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product or referenced sale not found"},
        409: {"model": ErrorResponse, "description": "Cancelled sale, over-return, or idempotency mismatch"},
        422: {"description": "Validation error"},
    },
)
def sale_return_endpoint(
    payload: SaleReturnRequest,
    response: Response,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    result, is_replay = inventory_service.record_sale_return(
        db=db,
        business_id=UUID(business["business_id"]),
        user_id=UUID(business["user_id"]),
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return result


# NOTE: Static path `/low-stock` must be declared BEFORE `/{product_id}`.
@router.get(
    "/low-stock",
    response_model=LowStockListResponse,
    summary="List low-stock and out-of-stock products",
    description=(
        "Returns products whose current ledger balance is at or below their "
        "effective threshold (`COALESCE(product.low_stock_threshold, threshold)`)."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid store"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
    },
)
def list_low_stock_endpoint(
    store_id: UUID | None = Query(default=None, description="Optional store filter"),
    threshold: Decimal = Query(
        default=Decimal("10.00"),
        ge=Decimal("0"),
        description="Default low-stock threshold used when a product has no custom threshold",
    ),
    search: str | None = Query(default=None, description="Search by product name or SKU"),
    include_inactive: bool = Query(default=False, description="Include inactive products"),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    items, total = inventory_service.list_low_stock(
        db=db,
        business_id=UUID(business["business_id"]),
        store_id=store_id,
        search=search,
        include_inactive=include_inactive,
        default_threshold=threshold,
        skip=skip,
        limit=limit,
    )
    return LowStockListResponse(
        default_threshold=inventory_service.quantize_decimal(threshold),
        store_id=store_id,
        items=items,
        total=total,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/",
    response_model=InventoryListResponse,
    summary="List current inventory balances",
    description=(
        "Returns paginated current stock balances calculated strictly from the "
        "inventory ledger for the authenticated business."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid store"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
    },
)
def list_inventory_endpoint(
    store_id: UUID | None = Query(default=None, description="Optional store filter"),
    search: str | None = Query(default=None, description="Search by product name or SKU"),
    include_inactive: bool = Query(default=False, description="Include inactive products"),
    threshold: Decimal = Query(
        default=Decimal("10.00"),
        ge=Decimal("0"),
        description="Default low-stock threshold used when computing stock_status",
    ),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    items, total = inventory_service.list_inventory(
        db=db,
        business_id=UUID(business["business_id"]),
        store_id=store_id,
        search=search,
        include_inactive=include_inactive,
        default_threshold=threshold,
        skip=skip,
        limit=limit,
    )
    return InventoryListResponse(items=items, total=total, skip=skip, limit=limit)


@router.get(
    "/{product_id}",
    response_model=InventoryBalanceResponse,
    summary="Get current inventory balance for one product",
    responses={
        400: {"model": ErrorResponse, "description": "Invalid store"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product not found in this business"},
    },
)
def get_inventory_item_endpoint(
    product_id: UUID,
    store_id: UUID | None = Query(default=None, description="Optional store filter"),
    threshold: Decimal = Query(default=Decimal("10.00"), ge=Decimal("0")),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    return inventory_service.get_inventory_item(
        db=db,
        business_id=UUID(business["business_id"]),
        product_id=product_id,
        store_id=store_id,
        default_threshold=threshold,
    )


@router.get(
    "/{product_id}/history",
    response_model=InventoryHistoryResponse,
    summary="Get inventory movement history for a product",
    description=(
        "Returns paginated, immutable ledger entries for a product ordered newest-first. "
        "Supports optional `store_id` and `movement_type` filtering."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid store"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired token"},
        403: {"model": ErrorResponse, "description": "User does not belong to this business"},
        404: {"model": ErrorResponse, "description": "Product not found in this business"},
    },
)
def get_inventory_history_endpoint(
    product_id: UUID,
    store_id: UUID | None = Query(default=None, description="Optional store filter"),
    movement_type: InventoryMovementType | None = Query(
        default=None,
        description="Filter history by movement type",
    ),
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    return inventory_service.get_inventory_history(
        db=db,
        business_id=UUID(business["business_id"]),
        product_id=product_id,
        store_id=store_id,
        movement_type=movement_type,
        skip=skip,
        limit=limit,
    )

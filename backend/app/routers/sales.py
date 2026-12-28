from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.orm import Session

from app.schemas.sale import (
    ErrorResponse,
    SaleCancelRequest,
    SaleCreate,
    SaleDetailResponse,
    SaleListResponse,
    SaleStatus,
)
from app.services import sales as sales_service
from app.tenancy import get_current_business, get_db

router = APIRouter(prefix="/sales", tags=["Sales"])


@router.post(
    "/",
    response_model=SaleDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a sale and deduct inventory atomically",
    description=(
        "Creates a completed sale with one or more line items and records matching "
        "negative stock movements in `inventory_movements` inside a single database "
        "transaction. Monetary totals are always computed on the backend using Decimal "
        "arithmetic. Concurrent sales for the same product(s) are serialized via "
        "deterministic `SELECT ... FOR UPDATE` row locks to prevent overselling. "
        "Supply the optional `Idempotency-Key` header to safely retry requests without "
        "creating duplicate sales or double-deducting stock (replays return `200 OK` "
        "with header `X-Idempotent-Replay: true`)."
    ),
    responses={
        200: {"description": "Idempotent replay of a previously processed sale"},
        400: {
            "model": ErrorResponse,
            "description": "Invalid store, missing/inactive product, missing unit price, or discount exceeds subtotal",
        },
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired bearer token"},
        403: {"model": ErrorResponse, "description": "User does not belong to the requested business"},
        409: {
            "model": ErrorResponse,
            "description": "Insufficient stock, duplicate invoice number, or Idempotency-Key payload mismatch",
        },
        422: {"description": "Request validation error (e.g. zero/negative quantity or empty items)"},
    },
)
def create_sale_endpoint(
    payload: SaleCreate,
    response: Response,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        description="Optional unique key (1-128 chars) to prevent duplicate sale processing.",
    ),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    business_id = UUID(business["business_id"])
    user_id = UUID(business["user_id"])

    sale_detail, is_replay = sales_service.create_sale(
        db=db,
        business_id=business_id,
        user_id=user_id,
        payload=payload,
        idempotency_key=idempotency_key,
    )
    if is_replay:
        response.status_code = status.HTTP_200_OK
        response.headers["X-Idempotent-Replay"] = "true"
    return sale_detail


@router.get(
    "/",
    response_model=SaleListResponse,
    summary="List sales history with pagination and date filters",
    description=(
        "Returns paginated sales belonging to the authenticated business ordered by "
        "`sold_at` descending. Supports optional filtering by `store_id`, `status`, "
        "`date_from` (inclusive UTC date), and `date_to` (inclusive UTC date)."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid store or date range (date_from > date_to)"},
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired bearer token"},
        403: {"model": ErrorResponse, "description": "User does not belong to the requested business"},
    },
)
def list_sales_endpoint(
    store_id: UUID | None = Query(default=None, description="Filter sales by store UUID"),
    sale_status: SaleStatus | None = Query(
        default=None,
        alias="status",
        description="Filter sales by status",
    ),
    date_from: date | None = Query(
        default=None,
        description="Inclusive start date (YYYY-MM-DD, UTC)",
    ),
    date_to: date | None = Query(
        default=None,
        description="Inclusive end date (YYYY-MM-DD, UTC)",
    ),
    skip: int = Query(default=0, ge=0, description="Number of records to skip"),
    limit: int = Query(default=20, ge=1, le=100, description="Maximum records to return (1-100)"),
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    business_id = UUID(business["business_id"])
    items, total = sales_service.list_sales(
        db=db,
        business_id=business_id,
        store_id=store_id,
        sale_status=sale_status,
        date_from=date_from,
        date_to=date_to,
        skip=skip,
        limit=limit,
    )
    return SaleListResponse(items=items, total=total, skip=skip, limit=limit)


@router.get(
    "/{sale_id}",
    response_model=SaleDetailResponse,
    summary="Get sale details and inventory ledger movements",
    description=(
        "Returns a single sale belonging to the authenticated business along with its "
        "line items and associated inventory movement ledger entries."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired bearer token"},
        403: {"model": ErrorResponse, "description": "User does not belong to the requested business"},
        404: {"model": ErrorResponse, "description": "Sale not found in this business"},
    },
)
def get_sale_endpoint(
    sale_id: UUID,
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    business_id = UUID(business["business_id"])
    return sales_service.get_sale(db=db, business_id=business_id, sale_id=sale_id)


@router.post(
    "/{sale_id}/cancel",
    response_model=SaleDetailResponse,
    summary="Cancel a completed sale and restore inventory",
    description=(
        "Marks a completed sale as `cancelled` and creates reversing `return` entries "
        "in `inventory_movements` within a single database transaction. Historical sale "
        "rows, line items, and original inventory movements are never deleted."
    ),
    responses={
        401: {"model": ErrorResponse, "description": "Missing, invalid, or expired bearer token"},
        403: {"model": ErrorResponse, "description": "User does not belong to the requested business"},
        404: {"model": ErrorResponse, "description": "Sale not found in this business"},
        409: {
            "model": ErrorResponse,
            "description": "Sale is not in completed status or cannot be reversed",
        },
    },
)
def cancel_sale_endpoint(
    sale_id: UUID,
    payload: SaleCancelRequest | None = None,
    db: Session = Depends(get_db),
    business: dict = Depends(get_current_business),
):
    business_id = UUID(business["business_id"])
    user_id = UUID(business["user_id"])
    return sales_service.cancel_sale(
        db=db,
        business_id=business_id,
        user_id=user_id,
        sale_id=sale_id,
        payload=payload,
    )

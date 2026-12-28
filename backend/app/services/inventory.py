import hashlib
import json
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import and_, case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    AuditLog,
    InventoryMovement,
    Product,
    Sale,
    SaleItem,
    Store,
)
from app.schemas.inventory import (
    InventoryBalanceResponse,
    InventoryHistoryResponse,
    InventoryMovementDetail,
    InventoryMutationResponse,
    MAX_DECIMAL_12_2,
    OpeningStockRequest,
    SaleReturnRequest,
    StockAdjustmentRequest,
    StockInRequest,
    StockStatus,
)

TWO_PLACES = Decimal("0.01")
DEFAULT_LOW_STOCK_THRESHOLD = Decimal("10.00")

OUTBOUND_ADJUSTMENT_TYPES = {"adjustment_out", "damage", "loss"}


def quantize_decimal(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def ensure_fits_numeric_12_2(value: Decimal, field_name: str) -> None:
    if abs(value) > MAX_DECIMAL_12_2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} exceeds maximum supported amount ({MAX_DECIMAL_12_2})",
        )


def normalize_idempotency_key(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    stripped = idempotency_key.strip()
    if not stripped:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header must not be blank",
        )
    if len(stripped) > 128:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key header must be at most 128 characters",
        )
    return stripped


def extract_constraint_name(error: IntegrityError) -> str | None:
    orig = getattr(error, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def _compute_hash(payload: dict) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def resolve_store(
    db: Session,
    business_id: UUID,
    store_id: UUID | None,
    require_active: bool = True,
) -> Store:
    if store_id is not None:
        store = (
            db.query(Store)
            .filter(Store.id == store_id, Store.business_id == business_id)
            .first()
        )
        if not store:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Store not found in this business",
            )
        if require_active and not store.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Store is inactive and cannot record inventory movements",
            )
        return store

    active_stores = (
        db.query(Store)
        .filter(Store.business_id == business_id, Store.is_active.is_(True))
        .limit(2)
        .all()
    )
    if len(active_stores) == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No active store found for this business. Create a store before managing inventory.",
        )
    if len(active_stores) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="store_id is required when the business has multiple active stores.",
        )
    return active_stores[0]


def get_stock_balances(
    db: Session,
    business_id: UUID,
    store_id: UUID | None,
    product_ids: list[UUID],
) -> dict[UUID, Decimal]:
    """Compute current stock per product strictly from the inventory ledger.

    When store_id is None, aggregates across all stores for the business.
    """
    if not product_ids:
        return {}

    query = db.query(
        InventoryMovement.product_id,
        func.coalesce(func.sum(InventoryMovement.quantity), Decimal("0.00")),
    ).filter(
        InventoryMovement.business_id == business_id,
        InventoryMovement.product_id.in_(product_ids),
    )
    if store_id is not None:
        query = query.filter(InventoryMovement.store_id == store_id)

    rows = query.group_by(InventoryMovement.product_id).all()
    balances = {pid: Decimal("0.00") for pid in product_ids}
    for product_id, balance in rows:
        balances[product_id] = quantize_decimal(Decimal(balance))
    return balances


def get_product_stock(
    db: Session,
    business_id: UUID,
    store_id: UUID | None,
    product_id: UUID,
) -> Decimal:
    return get_stock_balances(db, business_id, store_id, [product_id])[product_id]


def _compute_stock_status(
    current_stock: Decimal,
    effective_threshold: Decimal,
) -> StockStatus:
    if current_stock <= Decimal("0.00"):
        return "out_of_stock"
    if current_stock <= effective_threshold:
        return "low_stock"
    return "healthy"


def _serialize_movement(
    movement: InventoryMovement,
    product: Product | None = None,
) -> InventoryMovementDetail:
    prod = product or movement.product
    return InventoryMovementDetail(
        id=movement.id,
        business_id=movement.business_id,
        store_id=movement.store_id,
        product_id=movement.product_id,
        product_sku=prod.sku if prod else None,
        product_name=prod.name if prod else None,
        movement_type=movement.movement_type,
        quantity=quantize_decimal(Decimal(movement.quantity)),
        reference=movement.reference,
        reference_type=movement.reference_type,
        reference_id=movement.reference_id,
        notes=movement.notes,
        created_by=movement.created_by,
        created_at=movement.created_at,
    )


def _check_movement_idempotency(
    db: Session,
    business_id: UUID,
    idempotency_key: str | None,
    request_hash: str,
) -> InventoryMutationResponse | None:
    if idempotency_key is None:
        return None
    existing = (
        db.query(InventoryMovement)
        .filter(
            InventoryMovement.business_id == business_id,
            InventoryMovement.idempotency_key == idempotency_key,
        )
        .first()
    )
    if not existing:
        return None
    if existing.request_hash != request_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency-Key has already been used with a different request payload",
        )
    product = (
        db.query(Product)
        .filter(Product.id == existing.product_id, Product.business_id == business_id)
        .first()
    )
    balance = get_product_stock(db, business_id, existing.store_id, existing.product_id)
    return InventoryMutationResponse(
        movement=_serialize_movement(existing, product),
        product_id=existing.product_id,
        store_id=existing.store_id,
        product_sku=product.sku if product else "",
        product_name=product.name if product else "",
        current_stock=balance,
        restocked=True if existing.movement_type == "sale_return" else None,
        message="Inventory movement already recorded (idempotent replay)",
    )


def _lock_product(
    db: Session,
    business_id: UUID,
    product_id: UUID,
    *,
    require_active: bool = False,
) -> Product:
    product = (
        db.query(Product)
        .filter(Product.id == product_id, Product.business_id == business_id)
        .with_for_update()
        .first()
    )
    if not product:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this business",
        )
    if require_active and not product.is_active:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Product is inactive: {product.sku} ({product.name})",
        )
    return product


def _handle_movement_integrity_error(
    db: Session,
    business_id: UUID,
    idempotency_key: str | None,
    request_hash: str,
    exc: IntegrityError,
) -> InventoryMutationResponse:
    db.rollback()
    constraint = extract_constraint_name(exc)
    if idempotency_key is not None and constraint == "uq_inventory_movements_business_idempotency_key":
        replay = _check_movement_idempotency(db, business_id, idempotency_key, request_hash)
        if replay is not None:
            return replay
    if constraint == "uq_opening_stock_per_store_product":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Opening stock has already been recorded for this product in this store",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="Inventory movement could not be recorded due to a database constraint conflict",
    )


def record_opening_stock(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    payload: OpeningStockRequest,
    idempotency_key: str | None = None,
) -> tuple[InventoryMutationResponse, bool]:
    idem_key = normalize_idempotency_key(idempotency_key)
    store = resolve_store(db, business_id, payload.store_id, require_active=True)
    quantity = quantize_decimal(payload.quantity)
    ensure_fits_numeric_12_2(quantity, "quantity")
    threshold = (
        quantize_decimal(payload.low_stock_threshold)
        if payload.low_stock_threshold is not None
        else None
    )

    request_hash = _compute_hash(
        {
            "op": "opening_stock",
            "business_id": str(business_id),
            "store_id": str(store.id),
            "product_id": str(payload.product_id),
            "quantity": str(quantity),
            "low_stock_threshold": str(threshold) if threshold is not None else None,
            "reference": payload.reference,
            "notes": payload.notes,
        }
    )

    replay = _check_movement_idempotency(db, business_id, idem_key, request_hash)
    if replay is not None:
        return replay, True

    try:
        product = _lock_product(db, business_id, payload.product_id, require_active=True)

        existing_opening = (
            db.query(InventoryMovement.id)
            .filter(
                InventoryMovement.business_id == business_id,
                InventoryMovement.store_id == store.id,
                InventoryMovement.product_id == product.id,
                InventoryMovement.movement_type == "opening_stock",
            )
            .first()
        )
        if existing_opening:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Opening stock has already been recorded for {product.sku} ({product.name}) "
                    "in this store. Use stock-in or adjustments for subsequent changes."
                ),
            )

        if threshold is not None:
            product.low_stock_threshold = threshold

        movement = InventoryMovement(
            business_id=business_id,
            store_id=store.id,
            product_id=product.id,
            movement_type="opening_stock",
            quantity=quantity,
            reference=payload.reference or "OPENING",
            reference_type="opening_stock",
            notes=payload.notes or f"Opening stock set for {product.sku}",
            created_by=user_id,
            idempotency_key=idem_key,
            request_hash=request_hash if idem_key is not None else None,
        )
        db.add(movement)
        db.flush()

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action="inventory.opening_stock",
                entity_type="product",
                entity_id=product.id,
                description=f"Set opening stock for {product.sku} to {quantity}",
            )
        )

        new_balance = get_product_stock(db, business_id, store.id, product.id)
        db.commit()
        db.refresh(movement)

        return (
            InventoryMutationResponse(
                movement=_serialize_movement(movement, product),
                product_id=product.id,
                store_id=store.id,
                product_sku=product.sku,
                product_name=product.name,
                current_stock=new_balance,
                message="Opening stock recorded successfully",
            ),
            False,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        replay = _handle_movement_integrity_error(db, business_id, idem_key, request_hash, exc)
        return replay, True
    except Exception:
        db.rollback()
        raise


def record_stock_in(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    payload: StockInRequest,
    idempotency_key: str | None = None,
) -> tuple[InventoryMutationResponse, bool]:
    idem_key = normalize_idempotency_key(idempotency_key)
    store = resolve_store(db, business_id, payload.store_id, require_active=True)
    quantity = quantize_decimal(payload.quantity)
    ensure_fits_numeric_12_2(quantity, "quantity")

    request_hash = _compute_hash(
        {
            "op": "stock_in",
            "business_id": str(business_id),
            "store_id": str(store.id),
            "product_id": str(payload.product_id),
            "quantity": str(quantity),
            "reference_type": payload.reference_type,
            "reference_id": str(payload.reference_id) if payload.reference_id else None,
            "reference": payload.reference,
            "notes": payload.notes,
        }
    )

    replay = _check_movement_idempotency(db, business_id, idem_key, request_hash)
    if replay is not None:
        return replay, True

    try:
        product = _lock_product(db, business_id, payload.product_id, require_active=True)

        movement = InventoryMovement(
            business_id=business_id,
            store_id=store.id,
            product_id=product.id,
            movement_type="stock_in",
            quantity=quantity,
            reference=payload.reference,
            reference_type=payload.reference_type or "stock_in",
            reference_id=payload.reference_id,
            notes=payload.notes or f"Stock received for {product.sku}",
            created_by=user_id,
            idempotency_key=idem_key,
            request_hash=request_hash if idem_key is not None else None,
        )
        db.add(movement)
        db.flush()

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action="inventory.stock_in",
                entity_type="product",
                entity_id=product.id,
                description=f"Received {quantity} units of {product.sku}",
            )
        )

        new_balance = get_product_stock(db, business_id, store.id, product.id)
        db.commit()
        db.refresh(movement)

        return (
            InventoryMutationResponse(
                movement=_serialize_movement(movement, product),
                product_id=product.id,
                store_id=store.id,
                product_sku=product.sku,
                product_name=product.name,
                current_stock=new_balance,
                message="Stock received successfully",
            ),
            False,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        replay = _handle_movement_integrity_error(db, business_id, idem_key, request_hash, exc)
        return replay, True
    except Exception:
        db.rollback()
        raise


def record_adjustment(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    payload: StockAdjustmentRequest,
    idempotency_key: str | None = None,
) -> tuple[InventoryMutationResponse, bool]:
    idem_key = normalize_idempotency_key(idempotency_key)
    store = resolve_store(db, business_id, payload.store_id, require_active=True)
    magnitude = quantize_decimal(payload.quantity)
    ensure_fits_numeric_12_2(magnitude, "quantity")

    is_outbound = payload.movement_type in OUTBOUND_ADJUSTMENT_TYPES
    signed_qty = -magnitude if is_outbound else magnitude

    request_hash = _compute_hash(
        {
            "op": "adjustment",
            "business_id": str(business_id),
            "store_id": str(store.id),
            "product_id": str(payload.product_id),
            "movement_type": payload.movement_type,
            "quantity": str(magnitude),
            "reference": payload.reference,
            "notes": payload.notes,
        }
    )

    replay = _check_movement_idempotency(db, business_id, idem_key, request_hash)
    if replay is not None:
        return replay, True

    try:
        product = _lock_product(db, business_id, payload.product_id, require_active=False)

        if is_outbound:
            available = get_product_stock(db, business_id, store.id, product.id)
            if available < magnitude:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Insufficient stock for {product.sku} ({product.name}): "
                        f"available {available}, requested deduction {magnitude}"
                    ),
                )

        movement = InventoryMovement(
            business_id=business_id,
            store_id=store.id,
            product_id=product.id,
            movement_type=payload.movement_type,
            quantity=signed_qty,
            reference=payload.reference,
            reference_type="manual_adjustment",
            notes=payload.notes,
            created_by=user_id,
            idempotency_key=idem_key,
            request_hash=request_hash if idem_key is not None else None,
        )
        db.add(movement)
        db.flush()

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action=f"inventory.{payload.movement_type}",
                entity_type="product",
                entity_id=product.id,
                description=f"{payload.movement_type} ({signed_qty}) for {product.sku}: {payload.notes}",
            )
        )

        new_balance = get_product_stock(db, business_id, store.id, product.id)
        db.commit()
        db.refresh(movement)

        return (
            InventoryMutationResponse(
                movement=_serialize_movement(movement, product),
                product_id=product.id,
                store_id=store.id,
                product_sku=product.sku,
                product_name=product.name,
                current_stock=new_balance,
                message=f"Inventory {payload.movement_type} recorded successfully",
            ),
            False,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        replay = _handle_movement_integrity_error(db, business_id, idem_key, request_hash, exc)
        return replay, True
    except Exception:
        db.rollback()
        raise


def record_sale_return(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    payload: SaleReturnRequest,
    idempotency_key: str | None = None,
) -> tuple[InventoryMutationResponse, bool]:
    """Record a customer sale return.

    Inventory is increased ONLY when `restocked` is True. When `sale_id` is
    supplied, ensures the sale belongs to this business, was completed, and
    prevents returning more units than originally sold for that product.
    """
    idem_key = normalize_idempotency_key(idempotency_key)
    store = resolve_store(db, business_id, payload.store_id, require_active=True)
    quantity = quantize_decimal(payload.quantity)
    ensure_fits_numeric_12_2(quantity, "quantity")

    request_hash = _compute_hash(
        {
            "op": "sale_return",
            "business_id": str(business_id),
            "store_id": str(store.id),
            "product_id": str(payload.product_id),
            "sale_id": str(payload.sale_id) if payload.sale_id else None,
            "quantity": str(quantity),
            "restocked": payload.restocked,
            "reference": payload.reference,
            "notes": payload.notes,
        }
    )

    if payload.restocked:
        replay = _check_movement_idempotency(db, business_id, idem_key, request_hash)
        if replay is not None:
            return replay, True

    try:
        product = _lock_product(db, business_id, payload.product_id, require_active=False)

        sale: Sale | None = None
        if payload.sale_id is not None:
            sale = (
                db.query(Sale)
                .filter(Sale.id == payload.sale_id, Sale.business_id == business_id)
                .with_for_update()
                .first()
            )
            if not sale:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Sale not found in this business",
                )
            if sale.status == "cancelled":
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Cannot record a return against a cancelled sale",
                )
            if sale.store_id != store.id:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Return store does not match the original sale's store",
                )

            sold_qty = quantize_decimal(
                Decimal(
                    db.query(func.coalesce(func.sum(SaleItem.quantity), Decimal("0.00")))
                    .filter(SaleItem.sale_id == sale.id, SaleItem.product_id == product.id)
                    .scalar()
                )
            )
            if sold_qty <= Decimal("0.00"):
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Product {product.sku} was not part of sale {sale.invoice_number or sale.id}",
                )

            already_returned = quantize_decimal(
                Decimal(
                    db.query(
                        func.coalesce(func.sum(InventoryMovement.quantity), Decimal("0.00"))
                    )
                    .filter(
                        InventoryMovement.business_id == business_id,
                        InventoryMovement.reference_type == "sale_return",
                        InventoryMovement.reference_id == sale.id,
                        InventoryMovement.product_id == product.id,
                        InventoryMovement.movement_type == "sale_return",
                    )
                    .scalar()
                )
            )
            remaining_returnable = quantize_decimal(sold_qty - already_returned)
            if quantity > remaining_returnable:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Return quantity ({quantity}) exceeds remaining returnable quantity "
                        f"({remaining_returnable}) for {product.sku}"
                    ),
                )

        if not payload.restocked:
            current_balance = get_product_stock(db, business_id, store.id, product.id)
            db.add(
                AuditLog(
                    business_id=business_id,
                    user_id=user_id,
                    action="inventory.sale_return_not_restocked",
                    entity_type="product",
                    entity_id=product.id,
                    description=(
                        f"Recorded non-restocked return of {quantity} {product.sku}; "
                        f"stock unchanged"
                    ),
                )
            )
            db.commit()
            return (
                InventoryMutationResponse(
                    movement=None,
                    product_id=product.id,
                    store_id=store.id,
                    product_sku=product.sku,
                    product_name=product.name,
                    current_stock=current_balance,
                    restocked=False,
                    message="Return recorded without increasing stock (item not physically restocked)",
                ),
                False,
            )

        ref_label = payload.reference or (sale.invoice_number if sale else None)
        movement = InventoryMovement(
            business_id=business_id,
            store_id=store.id,
            product_id=product.id,
            movement_type="sale_return",
            quantity=quantity,
            reference=ref_label,
            reference_type="sale_return",
            reference_id=sale.id if sale else None,
            notes=payload.notes or f"Restocked sale return for {product.sku}",
            created_by=user_id,
            idempotency_key=idem_key,
            request_hash=request_hash if idem_key is not None else None,
        )
        db.add(movement)
        db.flush()

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action="inventory.sale_return",
                entity_type="product",
                entity_id=product.id,
                description=f"Restocked {quantity} returned units of {product.sku}",
            )
        )

        new_balance = get_product_stock(db, business_id, store.id, product.id)
        db.commit()
        db.refresh(movement)

        return (
            InventoryMutationResponse(
                movement=_serialize_movement(movement, product),
                product_id=product.id,
                store_id=store.id,
                product_sku=product.sku,
                product_name=product.name,
                current_stock=new_balance,
                restocked=True,
                message="Sale return restocked into inventory",
            ),
            False,
        )
    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        replay = _handle_movement_integrity_error(db, business_id, idem_key, request_hash, exc)
        return replay, True
    except Exception:
        db.rollback()
        raise


def _build_inventory_balance_query(
    db: Session,
    business_id: UUID,
    store_id: UUID | None,
    search: str | None,
    include_inactive: bool,
    low_stock_only: bool,
    default_threshold: Decimal,
):
    if store_id is not None:
        resolve_store(db, business_id, store_id, require_active=False)

    join_cond = [
        InventoryMovement.product_id == Product.id,
        InventoryMovement.business_id == business_id,
    ]
    if store_id is not None:
        join_cond.append(InventoryMovement.store_id == store_id)

    stock_expr = func.coalesce(func.sum(InventoryMovement.quantity), Decimal("0.00"))
    last_move_expr = func.max(InventoryMovement.created_at)
    effective_threshold_expr = func.coalesce(Product.low_stock_threshold, default_threshold)

    query = (
        db.query(
            Product,
            stock_expr.label("current_stock"),
            last_move_expr.label("last_movement_at"),
            effective_threshold_expr.label("effective_threshold"),
        )
        .outerjoin(InventoryMovement, and_(*join_cond))
        .filter(Product.business_id == business_id)
    )

    if not include_inactive:
        query = query.filter(Product.is_active.is_(True))

    if search and search.strip():
        term = f"%{search.strip()}%"
        query = query.filter(or_(Product.name.ilike(term), Product.sku.ilike(term)))

    query = query.group_by(Product.id)

    if low_stock_only:
        query = query.having(stock_expr <= effective_threshold_expr)

    return query, stock_expr


def _row_to_balance(
    product: Product,
    raw_stock: Decimal,
    last_movement_at: datetime | None,
    raw_effective_threshold: Decimal,
    store_id: UUID | None,
) -> InventoryBalanceResponse:
    current_stock = quantize_decimal(Decimal(raw_stock))
    effective_threshold = quantize_decimal(Decimal(raw_effective_threshold))
    return InventoryBalanceResponse(
        product_id=product.id,
        sku=product.sku,
        name=product.name,
        category=product.category,
        unit=product.unit,
        is_active=product.is_active,
        store_id=store_id,
        current_stock=current_stock,
        low_stock_threshold=(
            quantize_decimal(Decimal(product.low_stock_threshold))
            if product.low_stock_threshold is not None
            else None
        ),
        effective_threshold=effective_threshold,
        stock_status=_compute_stock_status(current_stock, effective_threshold),
        last_movement_at=last_movement_at,
    )


def list_inventory(
    db: Session,
    business_id: UUID,
    *,
    store_id: UUID | None = None,
    search: str | None = None,
    include_inactive: bool = False,
    default_threshold: Decimal = DEFAULT_LOW_STOCK_THRESHOLD,
    skip: int = 0,
    limit: int = 20,
) -> tuple[list[InventoryBalanceResponse], int]:
    threshold = quantize_decimal(default_threshold)
    query, _ = _build_inventory_balance_query(
        db=db,
        business_id=business_id,
        store_id=store_id,
        search=search,
        include_inactive=include_inactive,
        low_stock_only=False,
        default_threshold=threshold,
    )
    total = query.count()
    rows = query.order_by(Product.name.asc(), Product.sku.asc()).offset(skip).limit(limit).all()
    items = [
        _row_to_balance(prod, stock, last_at, eff_thresh, store_id)
        for prod, stock, last_at, eff_thresh in rows
    ]
    return items, total


def list_low_stock(
    db: Session,
    business_id: UUID,
    *,
    store_id: UUID | None = None,
    search: str | None = None,
    include_inactive: bool = False,
    default_threshold: Decimal = DEFAULT_LOW_STOCK_THRESHOLD,
    skip: int = 0,
    limit: int = 20,
) -> tuple[list[InventoryBalanceResponse], int]:
    threshold = quantize_decimal(default_threshold)
    query, stock_expr = _build_inventory_balance_query(
        db=db,
        business_id=business_id,
        store_id=store_id,
        search=search,
        include_inactive=include_inactive,
        low_stock_only=True,
        default_threshold=threshold,
    )
    total = query.count()
    rows = (
        query.order_by(
            case((stock_expr <= 0, 0), else_=1),
            stock_expr.asc(),
            Product.name.asc(),
        )
        .offset(skip)
        .limit(limit)
        .all()
    )
    items = [
        _row_to_balance(prod, stock, last_at, eff_thresh, store_id)
        for prod, stock, last_at, eff_thresh in rows
    ]
    return items, total


def get_inventory_item(
    db: Session,
    business_id: UUID,
    product_id: UUID,
    *,
    store_id: UUID | None = None,
    default_threshold: Decimal = DEFAULT_LOW_STOCK_THRESHOLD,
) -> InventoryBalanceResponse:
    if store_id is not None:
        resolve_store(db, business_id, store_id, require_active=False)

    product = (
        db.query(Product)
        .filter(Product.id == product_id, Product.business_id == business_id)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this business",
        )

    agg_query = db.query(
        func.coalesce(func.sum(InventoryMovement.quantity), Decimal("0.00")),
        func.max(InventoryMovement.created_at),
    ).filter(
        InventoryMovement.business_id == business_id,
        InventoryMovement.product_id == product.id,
    )
    if store_id is not None:
        agg_query = agg_query.filter(InventoryMovement.store_id == store_id)

    raw_stock, last_at = agg_query.one()
    eff_threshold = (
        Decimal(product.low_stock_threshold)
        if product.low_stock_threshold is not None
        else default_threshold
    )
    return _row_to_balance(product, raw_stock, last_at, eff_threshold, store_id)


def get_inventory_history(
    db: Session,
    business_id: UUID,
    product_id: UUID,
    *,
    store_id: UUID | None = None,
    movement_type: str | None = None,
    skip: int = 0,
    limit: int = 50,
) -> InventoryHistoryResponse:
    if store_id is not None:
        resolve_store(db, business_id, store_id, require_active=False)

    product = (
        db.query(Product)
        .filter(Product.id == product_id, Product.business_id == business_id)
        .first()
    )
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found in this business",
        )

    query = db.query(InventoryMovement).filter(
        InventoryMovement.business_id == business_id,
        InventoryMovement.product_id == product.id,
    )
    if store_id is not None:
        query = query.filter(InventoryMovement.store_id == store_id)
    if movement_type is not None:
        query = query.filter(InventoryMovement.movement_type == movement_type)

    total = query.count()
    movements = (
        query.order_by(InventoryMovement.created_at.desc(), InventoryMovement.id.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    current_stock = get_product_stock(db, business_id, store_id, product.id)

    return InventoryHistoryResponse(
        product_id=product.id,
        sku=product.sku,
        name=product.name,
        store_id=store_id,
        current_stock=current_stock,
        items=[_serialize_movement(m, product) for m in movements],
        total=total,
        skip=skip,
        limit=limit,
    )

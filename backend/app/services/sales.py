import hashlib
import json
import secrets
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models import (
    AuditLog,
    InventoryMovement,
    Product,
    Sale,
    SaleItem,
    Store,
    utc_now,
)
from app.schemas.sale import (
    InventoryMovementResponse,
    MAX_DECIMAL_12_2,
    SaleCancelRequest,
    SaleCreate,
    SaleDetailResponse,
    SaleItemResponse,
    SaleResponse,
)

TWO_PLACES = Decimal("0.01")


def quantize_decimal(value: Decimal) -> Decimal:
    return value.quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def ensure_fits_numeric_12_2(value: Decimal, field_name: str) -> None:
    if value > MAX_DECIMAL_12_2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"{field_name} exceeds maximum supported amount ({MAX_DECIMAL_12_2})",
        )


def generate_invoice_number(sold_at: datetime) -> str:
    date_part = sold_at.astimezone(timezone.utc).strftime("%Y%m%d")
    suffix = secrets.token_hex(4).upper()
    return f"INV-{date_part}-{suffix}"


def compute_request_hash(
    business_id: UUID,
    store_id: UUID,
    payload: SaleCreate,
) -> str:
    canonical = {
        "business_id": str(business_id),
        "store_id": str(store_id),
        "invoice_number": payload.invoice_number,
        "discount": str(quantize_decimal(payload.discount)),
        "tax": str(quantize_decimal(payload.tax)),
        "sold_at": (
            payload.sold_at.astimezone(timezone.utc).isoformat()
            if payload.sold_at is not None
            else None
        ),
        "items": [
            {
                "product_id": str(item.product_id),
                "quantity": str(quantize_decimal(item.quantity)),
                "unit_price": (
                    str(quantize_decimal(item.unit_price))
                    if item.unit_price is not None
                    else None
                ),
            }
            for item in payload.items
        ],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def get_stock_balances(
    db: Session,
    business_id: UUID,
    store_id: UUID,
    product_ids: list[UUID],
) -> dict[UUID, Decimal]:
    """Compute current stock per product from the inventory ledger.

    Current stock = SUM(signed quantity) over inventory_movements:
    opening_stock (+), purchase (+), return (+), sale (-), damage (-), adjustment (+/-).
    """
    if not product_ids:
        return {}

    rows = (
        db.query(
            InventoryMovement.product_id,
            func.coalesce(func.sum(InventoryMovement.quantity), Decimal("0.00")),
        )
        .filter(
            InventoryMovement.business_id == business_id,
            InventoryMovement.store_id == store_id,
            InventoryMovement.product_id.in_(product_ids),
        )
        .group_by(InventoryMovement.product_id)
        .all()
    )
    balances = {pid: Decimal("0.00") for pid in product_ids}
    for product_id, balance in rows:
        balances[product_id] = quantize_decimal(Decimal(balance))
    return balances


def get_product_stock(
    db: Session,
    business_id: UUID,
    store_id: UUID,
    product_id: UUID,
) -> Decimal:
    return get_stock_balances(db, business_id, store_id, [product_id])[product_id]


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
                detail="Store is inactive and cannot record sales",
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
            detail="No active store found for this business. Create a store before recording sales.",
        )
    if len(active_stores) > 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="store_id is required when the business has multiple active stores.",
        )
    return active_stores[0]


def _serialize_sale(sale: Sale) -> SaleResponse:
    return SaleResponse(
        id=sale.id,
        business_id=sale.business_id,
        store_id=sale.store_id,
        invoice_number=sale.invoice_number,
        receipt_number=sale.receipt_number,
        subtotal=quantize_decimal(Decimal(sale.subtotal)),
        discount=quantize_decimal(Decimal(sale.discount)),
        tax=quantize_decimal(Decimal(sale.tax)),
        total_amount=quantize_decimal(Decimal(sale.total_amount)),
        status=sale.status,
        sold_at=sale.sold_at,
        cancelled_at=sale.cancelled_at,
        cancel_reason=sale.cancel_reason,
        created_at=sale.created_at,
        items=[
            SaleItemResponse(
                id=item.id,
                sale_id=item.sale_id,
                product_id=item.product_id,
                product_sku=item.product.sku if item.product else None,
                product_name=item.product.name if item.product else None,
                quantity=quantize_decimal(Decimal(item.quantity)),
                unit_price=quantize_decimal(Decimal(item.unit_price)),
                line_total=quantize_decimal(Decimal(item.line_total)),
                created_at=item.created_at,
            )
            for item in sale.items
        ],
    )


def _load_sale_detail(db: Session, business_id: UUID, sale_id: UUID) -> SaleDetailResponse:
    sale = (
        db.query(Sale)
        .options(selectinload(Sale.items).selectinload(SaleItem.product))
        .filter(Sale.id == sale_id, Sale.business_id == business_id)
        .first()
    )
    if not sale:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Sale not found",
        )

    movements = (
        db.query(InventoryMovement)
        .filter(
            InventoryMovement.business_id == business_id,
            InventoryMovement.reference_id == sale.id,
            InventoryMovement.reference_type.in_(["sale", "sale_cancellation"]),
        )
        .order_by(InventoryMovement.created_at.asc(), InventoryMovement.id.asc())
        .all()
    )

    base = _serialize_sale(sale)
    return SaleDetailResponse(
        **base.model_dump(),
        movements=[InventoryMovementResponse.model_validate(m) for m in movements],
    )


def _extract_constraint_name(error: IntegrityError) -> str | None:
    orig = getattr(error, "orig", None)
    diag = getattr(orig, "diag", None)
    return getattr(diag, "constraint_name", None)


def create_sale(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    payload: SaleCreate,
    idempotency_key: str | None = None,
) -> tuple[SaleDetailResponse, bool]:
    """Create a sale, its line items, and negative stock ledger movements atomically.

    Returns (sale_detail, is_idempotent_replay).
    """
    idem_key = normalize_idempotency_key(idempotency_key)
    store = resolve_store(db, business_id, payload.store_id, require_active=True)
    request_hash = compute_request_hash(business_id, store.id, payload)

    # Fast-path idempotency check before taking product row locks.
    if idem_key is not None:
        existing_sale = (
            db.query(Sale)
            .filter(
                Sale.business_id == business_id,
                Sale.idempotency_key == idem_key,
            )
            .first()
        )
        if existing_sale:
            if existing_sale.request_hash != request_hash:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Idempotency-Key has already been used with a different request payload",
                )
            return _load_sale_detail(db, business_id, existing_sale.id), True

    # Sort unique product IDs before SELECT ... FOR UPDATE to prevent deadlocks
    # when concurrent sales overlap on the same products in different orders.
    sorted_product_ids = sorted({item.product_id for item in payload.items})

    try:
        products = (
            db.query(Product)
            .filter(
                Product.business_id == business_id,
                Product.id.in_(sorted_product_ids),
            )
            .order_by(Product.id.asc())
            .with_for_update()
            .all()
        )
        products_by_id = {product.id: product for product in products}

        missing_ids = [
            str(pid) for pid in sorted_product_ids if pid not in products_by_id
        ]
        if missing_ids:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Product(s) not found in this business: {', '.join(missing_ids)}",
            )

        for pid in sorted_product_ids:
            product = products_by_id[pid]
            if not product.is_active:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"Product is inactive and cannot be sold: {product.sku} ({product.name})",
                )

        # Compute line totals strictly on the backend using Decimal.
        computed_items: list[tuple[Product, Decimal, Decimal, Decimal]] = []
        requested_by_product: dict[UUID, Decimal] = defaultdict(lambda: Decimal("0.00"))
        subtotal = Decimal("0.00")

        for line in payload.items:
            product = products_by_id[line.product_id]
            quantity = quantize_decimal(line.quantity)
            if quantity <= Decimal("0.00"):
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Sale line item quantity must be greater than zero",
                )

            if line.unit_price is not None:
                unit_price = quantize_decimal(line.unit_price)
            elif product.selling_price is not None:
                unit_price = quantize_decimal(Decimal(product.selling_price))
            else:
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"unit_price is required for product without a default selling price: {product.sku}",
                )

            line_total = quantize_decimal(quantity * unit_price)
            ensure_fits_numeric_12_2(line_total, "line_total")
            subtotal = quantize_decimal(subtotal + line_total)
            ensure_fits_numeric_12_2(subtotal, "subtotal")

            requested_by_product[product.id] = quantize_decimal(
                requested_by_product[product.id] + quantity
            )
            computed_items.append((product, quantity, unit_price, line_total))

        discount = quantize_decimal(payload.discount)
        tax = quantize_decimal(payload.tax)
        if discount > subtotal:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Discount ({discount}) cannot exceed subtotal ({subtotal})",
            )

        total_amount = quantize_decimal(subtotal - discount + tax)
        ensure_fits_numeric_12_2(total_amount, "total_amount")

        # Validate available stock under the product row locks.
        balances = get_stock_balances(db, business_id, store.id, sorted_product_ids)
        for pid in sorted_product_ids:
            available = balances[pid]
            requested = requested_by_product[pid]
            if available < requested:
                product = products_by_id[pid]
                db.rollback()
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"Insufficient stock for {product.sku} ({product.name}): "
                        f"available {available}, requested {requested}"
                    ),
                )

        sold_at = payload.sold_at or utc_now()
        if sold_at.tzinfo is None:
            sold_at = sold_at.replace(tzinfo=timezone.utc)
        invoice_number = payload.invoice_number or generate_invoice_number(sold_at)

        sale = Sale(
            business_id=business_id,
            store_id=store.id,
            invoice_number=invoice_number,
            receipt_number=invoice_number,
            subtotal=subtotal,
            discount=discount,
            tax=tax,
            total_amount=total_amount,
            status="completed",
            idempotency_key=idem_key,
            request_hash=request_hash if idem_key is not None else None,
            sold_at=sold_at,
        )
        db.add(sale)
        db.flush()

        for product, quantity, unit_price, line_total in computed_items:
            db.add(
                SaleItem(
                    sale_id=sale.id,
                    product_id=product.id,
                    quantity=quantity,
                    unit_price=unit_price,
                    line_total=line_total,
                )
            )
            db.add(
                InventoryMovement(
                    business_id=business_id,
                    store_id=store.id,
                    product_id=product.id,
                    movement_type="sale",
                    quantity=-quantity,
                    reference=invoice_number,
                    reference_type="sale",
                    reference_id=sale.id,
                    notes=f"Stock deducted for sale {invoice_number}",
                )
            )

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action="sale.created",
                entity_type="sale",
                entity_id=sale.id,
                description=f"Created sale {invoice_number} totaling {total_amount}",
            )
        )

        db.commit()
        return _load_sale_detail(db, business_id, sale.id), False

    except HTTPException:
        db.rollback()
        raise
    except IntegrityError as exc:
        db.rollback()
        constraint = _extract_constraint_name(exc)
        if idem_key is not None and constraint == "uq_sales_business_idempotency_key":
            existing_sale = (
                db.query(Sale)
                .filter(
                    Sale.business_id == business_id,
                    Sale.idempotency_key == idem_key,
                )
                .first()
            )
            if existing_sale:
                if existing_sale.request_hash != request_hash:
                    raise HTTPException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Idempotency-Key has already been used with a different request payload",
                    )
                return _load_sale_detail(db, business_id, existing_sale.id), True
        if constraint == "uq_sales_business_invoice_number":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Invoice number already exists for this business",
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Sale could not be completed due to a database constraint conflict",
        )
    except Exception:
        db.rollback()
        raise


def list_sales(
    db: Session,
    business_id: UUID,
    store_id: UUID | None = None,
    sale_status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    skip: int = 0,
    limit: int = 20,
) -> tuple[list[SaleResponse], int]:
    if date_from and date_to and date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="date_from cannot be after date_to",
        )

    query = db.query(Sale).filter(Sale.business_id == business_id)

    if store_id is not None:
        resolve_store(db, business_id, store_id, require_active=False)
        query = query.filter(Sale.store_id == store_id)

    if sale_status is not None:
        query = query.filter(Sale.status == sale_status)

    if date_from is not None:
        start_dt = datetime.combine(date_from, time.min, tzinfo=timezone.utc)
        query = query.filter(Sale.sold_at >= start_dt)

    if date_to is not None:
        end_dt = datetime.combine(
            date_to + timedelta(days=1),
            time.min,
            tzinfo=timezone.utc,
        )
        query = query.filter(Sale.sold_at < end_dt)

    total = query.count()
    sales = (
        query.options(selectinload(Sale.items).selectinload(SaleItem.product))
        .order_by(Sale.sold_at.desc(), Sale.created_at.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )
    return [_serialize_sale(sale) for sale in sales], total


def get_sale(db: Session, business_id: UUID, sale_id: UUID) -> SaleDetailResponse:
    return _load_sale_detail(db, business_id, sale_id)


def cancel_sale(
    db: Session,
    business_id: UUID,
    user_id: UUID,
    sale_id: UUID,
    payload: SaleCancelRequest | None = None,
) -> SaleDetailResponse:
    """Cancel a completed sale and record reversing stock ledger movements atomically.

    Never deletes historical sale records, line items, or original movements.
    """
    reason = payload.reason if payload else None

    try:
        sale = (
            db.query(Sale)
            .filter(Sale.id == sale_id, Sale.business_id == business_id)
            .with_for_update()
            .first()
        )
        if not sale:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Sale not found",
            )

        if sale.status != "completed":
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Only completed sales can be cancelled (current status: {sale.status})",
            )

        original_movements = (
            db.query(InventoryMovement)
            .filter(
                InventoryMovement.business_id == business_id,
                InventoryMovement.reference_type == "sale",
                InventoryMovement.reference_id == sale.id,
                InventoryMovement.movement_type == "sale",
            )
            .order_by(InventoryMovement.product_id.asc(), InventoryMovement.created_at.asc())
            .all()
        )
        if not original_movements:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="No sale inventory movements found to reverse",
            )

        # Lock affected products in deterministic sorted order.
        sorted_product_ids = sorted({m.product_id for m in original_movements})
        (
            db.query(Product)
            .filter(
                Product.business_id == business_id,
                Product.id.in_(sorted_product_ids),
            )
            .order_by(Product.id.asc())
            .with_for_update()
            .all()
        )

        sale.status = "cancelled"
        sale.cancelled_at = utc_now()
        sale.cancel_reason = reason

        ref_label = sale.invoice_number or sale.receipt_number or str(sale.id)
        reversal_note = f"Reversal for cancelled sale {ref_label}"
        if reason:
            reversal_note = f"{reversal_note}: {reason}"

        for movement in original_movements:
            restored_quantity = quantize_decimal(-Decimal(movement.quantity))
            db.add(
                InventoryMovement(
                    business_id=business_id,
                    store_id=movement.store_id,
                    product_id=movement.product_id,
                    movement_type="return",
                    quantity=restored_quantity,
                    reference=sale.invoice_number or sale.receipt_number,
                    reference_type="sale_cancellation",
                    reference_id=sale.id,
                    notes=reversal_note,
                )
            )

        db.add(
            AuditLog(
                business_id=business_id,
                user_id=user_id,
                action="sale.cancelled",
                entity_type="sale",
                entity_id=sale.id,
                description=reversal_note,
            )
        )

        db.commit()
        return _load_sale_detail(db, business_id, sale.id)

    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise

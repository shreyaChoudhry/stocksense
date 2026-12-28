import asyncio
import json
import os
import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv

load_dotenv(BACKEND_DIR / ".env")

from sqlalchemy.exc import IntegrityError

from app.auth import get_current_user
from app.database import SessionLocal
from app.main import app
from app.models import (
    AuditLog,
    Business,
    InventoryMovement,
    Membership,
    Product,
    Sale,
    SaleItem,
    Store,
)
from app.services.sales import get_product_stock
from app.tenancy import get_db


class ASGIResponse:
    def __init__(self, status_code: int, headers: dict[str, str], body: bytes):
        self.status_code = status_code
        self.headers = headers
        self.body = body

    def json(self):
        return json.loads(self.body.decode("utf-8")) if self.body else None


def call_asgi(
    method: str,
    path: str,
    *,
    headers: dict[str, str] | None = None,
    query: dict[str, str] | None = None,
    json_body: dict | None = None,
) -> ASGIResponse:
    raw_body = json.dumps(json_body).encode("utf-8") if json_body is not None else b""
    req_headers: list[tuple[bytes, bytes]] = []
    if json_body is not None:
        req_headers.append((b"content-type", b"application/json"))
    req_headers.append((b"content-length", str(len(raw_body)).encode("latin-1")))
    for key, value in (headers or {}).items():
        req_headers.append((key.lower().encode("latin-1"), value.encode("latin-1")))

    query_string = urlencode(query or {}).encode("latin-1")
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method.upper(),
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("latin-1"),
        "query_string": query_string,
        "headers": req_headers,
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
    }

    sent = False
    status_code = 500
    resp_headers: dict[str, str] = {}
    body_chunks: list[bytes] = []

    async def receive():
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": raw_body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        nonlocal status_code, resp_headers
        if message["type"] == "http.response.start":
            status_code = message["status"]
            resp_headers = {
                k.decode("latin-1").lower(): v.decode("latin-1")
                for k, v in message.get("headers", [])
            }
        elif message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))

    asyncio.run(app(scope, receive, send))
    return ASGIResponse(status_code, resp_headers, b"".join(body_chunks))


class SalesApiTestCase(unittest.TestCase):
    def setUp(self):
        self.db = SessionLocal()
        self.user_a_id = uuid.uuid4()
        self.user_b_id = uuid.uuid4()
        self.active_user_id = self.user_a_id

        # Create isolated test businesses (A and B) with memberships and stores.
        self.business_a = Business(name=f"Test Biz A {uuid.uuid4().hex[:6]}")
        self.business_b = Business(name=f"Test Biz B {uuid.uuid4().hex[:6]}")
        self.db.add_all([self.business_a, self.business_b])
        self.db.flush()

        self.db.add_all(
            [
                Membership(
                    business_id=self.business_a.id,
                    user_id=self.user_a_id,
                    role="owner",
                ),
                Membership(
                    business_id=self.business_b.id,
                    user_id=self.user_b_id,
                    role="owner",
                ),
            ]
        )

        self.store_a = Store(
            business_id=self.business_a.id,
            name="Main Store A",
            is_active=True,
        )
        self.store_b = Store(
            business_id=self.business_b.id,
            name="Main Store B",
            is_active=True,
        )
        self.db.add_all([self.store_a, self.store_b])
        self.db.flush()

        self.prod_a1 = Product(
            business_id=self.business_a.id,
            sku=f"SKU-A1-{uuid.uuid4().hex[:6]}",
            name="Widget Alpha",
            unit="piece",
            cost_price=Decimal("10.00"),
            selling_price=Decimal("19.99"),
            is_active=True,
        )
        self.prod_a2 = Product(
            business_id=self.business_a.id,
            sku=f"SKU-A2-{uuid.uuid4().hex[:6]}",
            name="Widget Beta",
            unit="piece",
            cost_price=Decimal("5.00"),
            selling_price=Decimal("12.50"),
            is_active=True,
        )
        self.prod_inactive = Product(
            business_id=self.business_a.id,
            sku=f"SKU-INA-{uuid.uuid4().hex[:6]}",
            name="Discontinued Item",
            unit="piece",
            cost_price=Decimal("2.00"),
            selling_price=Decimal("5.00"),
            is_active=False,
        )
        self.prod_no_price = Product(
            business_id=self.business_a.id,
            sku=f"SKU-NP-{uuid.uuid4().hex[:6]}",
            name="Unpriced Item",
            unit="piece",
            cost_price=Decimal("2.00"),
            selling_price=None,
            is_active=True,
        )
        self.prod_b1 = Product(
            business_id=self.business_b.id,
            sku=f"SKU-B1-{uuid.uuid4().hex[:6]}",
            name="Biz B Exclusive",
            unit="piece",
            cost_price=Decimal("10.00"),
            selling_price=Decimal("30.00"),
            is_active=True,
        )
        self.db.add_all(
            [
                self.prod_a1,
                self.prod_a2,
                self.prod_inactive,
                self.prod_no_price,
                self.prod_b1,
            ]
        )
        self.db.flush()

        # Seed stock ledger movements for Business A and Business B.
        self.db.add_all(
            [
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a1.id,
                    movement_type="opening_stock",
                    quantity=Decimal("10.00"),
                    reference_type="opening_stock",
                    notes="Initial count",
                ),
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a2.id,
                    movement_type="opening_stock",
                    quantity=Decimal("20.00"),
                    reference_type="opening_stock",
                    notes="Initial count",
                ),
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_inactive.id,
                    movement_type="opening_stock",
                    quantity=Decimal("10.00"),
                    reference_type="opening_stock",
                    notes="Initial count",
                ),
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_no_price.id,
                    movement_type="opening_stock",
                    quantity=Decimal("10.00"),
                    reference_type="opening_stock",
                    notes="Initial count",
                ),
                InventoryMovement(
                    business_id=self.business_b.id,
                    store_id=self.store_b.id,
                    product_id=self.prod_b1.id,
                    movement_type="opening_stock",
                    quantity=Decimal("15.00"),
                    reference_type="opening_stock",
                    notes="Initial count",
                ),
            ]
        )
        self.db.commit()

        self._prev_overrides = dict(app.dependency_overrides)

        def override_user():
            return {
                "id": str(self.active_user_id),
                "email": "test@stocksense.local",
                "role": "authenticated",
            }

        def override_db():
            session = SessionLocal()
            try:
                yield session
            finally:
                session.close()

        app.dependency_overrides[get_current_user] = override_user
        app.dependency_overrides[get_db] = override_db

    def tearDown(self):
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self._prev_overrides)

        biz_ids = [self.business_a.id, self.business_b.id]
        cleanup = SessionLocal()
        try:
            # Delete in FK-safe order (sales -> sale_items cascade; stores RESTRICT sales).
            cleanup.query(AuditLog).filter(AuditLog.business_id.in_(biz_ids)).delete(
                synchronize_session=False
            )
            cleanup.query(InventoryMovement).filter(
                InventoryMovement.business_id.in_(biz_ids)
            ).delete(synchronize_session=False)
            sale_ids = [
                row[0]
                for row in cleanup.query(Sale.id)
                .filter(Sale.business_id.in_(biz_ids))
                .all()
            ]
            if sale_ids:
                cleanup.query(SaleItem).filter(SaleItem.sale_id.in_(sale_ids)).delete(
                    synchronize_session=False
                )
            cleanup.query(Sale).filter(Sale.business_id.in_(biz_ids)).delete(
                synchronize_session=False
            )
            cleanup.query(Product).filter(Product.business_id.in_(biz_ids)).delete(
                synchronize_session=False
            )
            cleanup.query(Store).filter(Store.business_id.in_(biz_ids)).delete(
                synchronize_session=False
            )
            cleanup.query(Membership).filter(
                Membership.business_id.in_(biz_ids)
            ).delete(synchronize_session=False)
            cleanup.query(Business).filter(Business.id.in_(biz_ids)).delete(
                synchronize_session=False
            )
            cleanup.commit()
        finally:
            cleanup.close()
            self.db.close()

    def headers_a(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Authorization": "Bearer test-token",
            "X-Business-ID": str(self.business_a.id),
        }
        if extra:
            h.update(extra)
        return h

    def headers_b(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h = {
            "Authorization": "Bearer test-token",
            "X-Business-ID": str(self.business_b.id),
        }
        if extra:
            h.update(extra)
        return h

    def _stock(self, business_id: uuid.UUID, store_id: uuid.UUID, product_id: uuid.UUID) -> Decimal:
        with SessionLocal() as s:
            return get_product_stock(s, business_id, store_id, product_id)

    def test_successful_sale_creation_and_stock_deduction(self):
        resp = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "store_id": str(self.store_a.id),
                "discount": "5.00",
                "tax": "2.50",
                # Tampered frontend totals must be ignored.
                "subtotal": "0.01",
                "total_amount": "0.01",
                "items": [
                    {
                        "product_id": str(self.prod_a1.id),
                        "quantity": "3",
                        "line_total": "0.01",
                    }
                ],
            },
        )
        self.assertEqual(resp.status_code, 201, resp.body)
        data = resp.json()
        # 3 * 19.99 = 59.97; 59.97 - 5.00 + 2.50 = 57.47
        self.assertEqual(Decimal(data["subtotal"]), Decimal("59.97"))
        self.assertEqual(Decimal(data["discount"]), Decimal("5.00"))
        self.assertEqual(Decimal(data["tax"]), Decimal("2.50"))
        self.assertEqual(Decimal(data["total_amount"]), Decimal("57.47"))
        self.assertEqual(data["status"], "completed")
        self.assertTrue(data["invoice_number"].startswith("INV-"))
        self.assertEqual(data["receipt_number"], data["invoice_number"])
        self.assertEqual(len(data["items"]), 1)
        self.assertEqual(Decimal(data["items"][0]["line_total"]), Decimal("59.97"))
        self.assertEqual(len(data["movements"]), 1)
        self.assertEqual(data["movements"][0]["movement_type"], "sale")
        self.assertEqual(Decimal(data["movements"][0]["quantity"]), Decimal("-3.00"))
        self.assertEqual(data["movements"][0]["reference_type"], "sale")
        self.assertEqual(data["movements"][0]["reference_id"], data["id"])

        # Stock reduced from 10 to 7.
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("7.00"),
        )

        # Audit log recorded.
        with SessionLocal() as s:
            audit = (
                s.query(AuditLog)
                .filter(
                    AuditLog.business_id == self.business_a.id,
                    AuditLog.entity_id == uuid.UUID(data["id"]),
                    AuditLog.action == "sale.created",
                )
                .first()
            )
            self.assertIsNotNone(audit)

    def test_multiple_products_and_custom_unit_price_decimal_math(self):
        # Also omits store_id to verify sole active store auto-resolution.
        resp = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "items": [
                    {
                        "product_id": str(self.prod_a1.id),
                        "quantity": "2",
                        "unit_price": "0.10",
                    },
                    {
                        "product_id": str(self.prod_a1.id),
                        "quantity": "1",
                        "unit_price": "0.10",
                    },
                    {
                        "product_id": str(self.prod_a2.id),
                        "quantity": "4",
                        "unit_price": "12.50",
                    },
                ],
                "discount": "0.30",
                "tax": "0.00",
            },
        )
        self.assertEqual(resp.status_code, 201, resp.body)
        data = resp.json()
        # 0.20 + 0.10 + 50.00 = 50.30; minus 0.30 = 50.00 exact (no float drift).
        self.assertEqual(Decimal(data["subtotal"]), Decimal("50.30"))
        self.assertEqual(Decimal(data["total_amount"]), Decimal("50.00"))
        self.assertEqual(len(data["items"]), 3)
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("7.00"),
        )
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a2.id),
            Decimal("16.00"),
        )

    def test_ledger_formula_all_movement_types(self):
        with SessionLocal() as s:
            s.add_all(
                [
                    InventoryMovement(
                        business_id=self.business_a.id,
                        store_id=self.store_a.id,
                        product_id=self.prod_a1.id,
                        movement_type="purchase",
                        quantity=Decimal("5.00"),
                    ),
                    InventoryMovement(
                        business_id=self.business_a.id,
                        store_id=self.store_a.id,
                        product_id=self.prod_a1.id,
                        movement_type="return",
                        quantity=Decimal("2.00"),
                    ),
                    InventoryMovement(
                        business_id=self.business_a.id,
                        store_id=self.store_a.id,
                        product_id=self.prod_a1.id,
                        movement_type="damage",
                        quantity=Decimal("-3.00"),
                    ),
                    InventoryMovement(
                        business_id=self.business_a.id,
                        store_id=self.store_a.id,
                        product_id=self.prod_a1.id,
                        movement_type="adjustment",
                        quantity=Decimal("-1.00"),
                    ),
                ]
            )
            s.commit()

        # 10 (opening) + 5 (purchase) + 2 (return) - 3 (damage) - 1 (adjustment) = 13
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("13.00"),
        )

    def test_insufficient_stock_rejected_including_duplicate_lines(self):
        # Single line exceeding stock (10 available, 11 requested).
        resp = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "items": [{"product_id": str(self.prod_a1.id), "quantity": "11"}]
            },
        )
        self.assertEqual(resp.status_code, 409, resp.body)
        self.assertIn("Insufficient stock", resp.json()["detail"])

        # Split across two lines for the same product (6 + 6 = 12 > 10).
        resp2 = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "items": [
                    {"product_id": str(self.prod_a1.id), "quantity": "6"},
                    {"product_id": str(self.prod_a1.id), "quantity": "6"},
                ]
            },
        )
        self.assertEqual(resp2.status_code, 409, resp2.body)
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("10.00"),
        )

    def test_invalid_zero_negative_and_inactive_rejections(self):
        # Zero quantity -> 422
        r0 = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_a1.id), "quantity": "0"}]},
        )
        self.assertEqual(r0.status_code, 422)

        # Negative quantity -> 422
        rn = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_a1.id), "quantity": "-2"}]},
        )
        self.assertEqual(rn.status_code, 422)

        # Non-existent product -> 400
        rm = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(uuid.uuid4()), "quantity": "1"}]},
        )
        self.assertEqual(rm.status_code, 400)

        # Inactive product -> 400
        ri = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_inactive.id), "quantity": "1"}]},
        )
        self.assertEqual(ri.status_code, 400)
        self.assertIn("inactive", ri.json()["detail"].lower())

        # Product without selling_price and no unit_price -> 400
        rnp = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_no_price.id), "quantity": "1"}]},
        )
        self.assertEqual(rnp.status_code, 400)

        # Discount exceeding subtotal -> 400
        rd = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "discount": "50.00",
                "items": [{"product_id": str(self.prod_a1.id), "quantity": "1"}],
            },
        )
        self.assertEqual(rd.status_code, 400)

    def test_cross_business_access_rejected(self):
        # Business A cannot sell Business B's product.
        resp_prod = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_b1.id), "quantity": "1"}]},
        )
        self.assertEqual(resp_prod.status_code, 400)

        # Business A cannot use Business B's store.
        resp_store = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "store_id": str(self.store_b.id),
                "items": [{"product_id": str(self.prod_a1.id), "quantity": "1"}],
            },
        )
        self.assertEqual(resp_store.status_code, 400)

        # User A cannot impersonate Business B via X-Business-ID.
        resp_hdr = call_asgi("GET", "/sales/", headers=self.headers_b())
        self.assertEqual(resp_hdr.status_code, 403)

        # Create a sale in Business A, then access it as User B in Business B.
        created = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_a1.id), "quantity": "2"}]},
        )
        self.assertEqual(created.status_code, 201)
        sale_id = created.json()["id"]

        self.active_user_id = self.user_b_id
        self.assertEqual(
            call_asgi("GET", f"/sales/{sale_id}", headers=self.headers_b()).status_code,
            404,
        )
        self.assertEqual(
            call_asgi(
                "POST", f"/sales/{sale_id}/cancel", headers=self.headers_b()
            ).status_code,
            404,
        )
        list_b = call_asgi("GET", "/sales/", headers=self.headers_b())
        self.assertEqual(list_b.status_code, 200)
        self.assertEqual(list_b.json()["total"], 0)

    def test_sale_cancellation_restores_stock_and_preserves_history(self):
        created = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={
                "items": [
                    {"product_id": str(self.prod_a1.id), "quantity": "4"},
                    {"product_id": str(self.prod_a2.id), "quantity": "5"},
                ]
            },
        )
        self.assertEqual(created.status_code, 201)
        sale_id = created.json()["id"]

        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("6.00"),
        )
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a2.id),
            Decimal("15.00"),
        )

        cancelled = call_asgi(
            "POST",
            f"/sales/{sale_id}/cancel",
            headers=self.headers_a(),
            json_body={"reason": "Customer returned items"},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.body)
        data = cancelled.json()
        self.assertEqual(data["status"], "cancelled")
        self.assertIsNotNone(data["cancelled_at"])
        self.assertEqual(data["cancel_reason"], "Customer returned items")
        # Both original 'sale' and reversing 'return' movements exist (immutable history).
        self.assertEqual(len(data["movements"]), 4)
        types = sorted(m["movement_type"] for m in data["movements"])
        self.assertEqual(types, ["return", "return", "sale", "sale"])

        # Stock fully restored.
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("10.00"),
        )
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a2.id),
            Decimal("20.00"),
        )

        # Double cancellation rejected.
        double_cancel = call_asgi(
            "POST",
            f"/sales/{sale_id}/cancel",
            headers=self.headers_a(),
        )
        self.assertEqual(double_cancel.status_code, 409)

    def test_transaction_rollback_on_mid_flight_failure(self):
        # Inject failure right when AuditLog is constructed (after Sale, SaleItem, InventoryMovement added).
        with patch("app.services.sales.AuditLog", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                call_asgi(
                    "POST",
                    "/sales/",
                    headers=self.headers_a(),
                    json_body={
                        "items": [{"product_id": str(self.prod_a1.id), "quantity": "3"}]
                    },
                )

        # Verify zero partial rows remain in sales, sale_items, or inventory_movements.
        with SessionLocal() as s:
            self.assertEqual(
                s.query(Sale).filter(Sale.business_id == self.business_a.id).count(), 0
            )
            self.assertEqual(
                s.query(InventoryMovement)
                .filter(
                    InventoryMovement.business_id == self.business_a.id,
                    InventoryMovement.movement_type == "sale",
                )
                .count(),
                0,
            )
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("10.00"),
        )

    def test_idempotency_replay_conflict_and_duplicate_invoice(self):
        idem_key = f"idem-{uuid.uuid4()}"
        body = {
            "invoice_number": f"INV-CUSTOM-{uuid.uuid4().hex[:6]}",
            "items": [{"product_id": str(self.prod_a1.id), "quantity": "2"}],
        }

        first = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a({"Idempotency-Key": idem_key}),
            json_body=body,
        )
        self.assertEqual(first.status_code, 201, first.body)

        # Identical retry returns 200 OK with X-Idempotent-Replay header and same sale.
        replay = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a({"Idempotency-Key": idem_key}),
            json_body=body,
        )
        self.assertEqual(replay.status_code, 200, replay.body)
        self.assertEqual(replay.headers.get("x-idempotent-replay"), "true")
        self.assertEqual(replay.json()["id"], first.json()["id"])

        # Stock deducted only once (10 - 2 = 8).
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("8.00"),
        )

        # Same idempotency key with DIFFERENT payload -> 409.
        mismatch = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a({"Idempotency-Key": idem_key}),
            json_body={
                "items": [{"product_id": str(self.prod_a1.id), "quantity": "3"}]
            },
        )
        self.assertEqual(mismatch.status_code, 409)

        # Same invoice_number with a NEW request -> 409.
        dup_inv = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body=body,
        )
        self.assertEqual(dup_inv.status_code, 409)

    def test_concurrent_stock_deduction_prevents_overselling(self):
        # Set prod_a1 stock to exactly 5 (10 opening - 5 damage).
        with SessionLocal() as s:
            s.add(
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a1.id,
                    movement_type="damage",
                    quantity=Decimal("-5.00"),
                )
            )
            s.commit()

        # 5 concurrent requests each requesting quantity 2 against stock 5.
        # Strictly 2 must succeed (deducting 4) and 3 must fail with 409 (stock remains 1).
        def worker(_idx: int) -> int:
            resp = call_asgi(
                "POST",
                "/sales/",
                headers=self.headers_a(),
                json_body={
                    "store_id": str(self.store_a.id),
                    "items": [{"product_id": str(self.prod_a1.id), "quantity": "2"}],
                },
            )
            return resp.status_code

        with ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(pool.map(worker, range(5)))

        self.assertEqual(statuses.count(201), 2, statuses)
        self.assertEqual(statuses.count(409), 3, statuses)
        self.assertEqual(
            self._stock(self.business_a.id, self.store_a.id, self.prod_a1.id),
            Decimal("1.00"),
        )

    def test_pagination_and_date_filtering(self):
        d1 = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
        d2 = datetime(2026, 12, 5, 12, 0, tzinfo=timezone.utc)
        d3 = datetime(2026, 12, 10, 23, 30, tzinfo=timezone.utc)
        for sold_dt in (d1, d2, d3):
            r = call_asgi(
                "POST",
                "/sales/",
                headers=self.headers_a(),
                json_body={
                    "sold_at": sold_dt.isoformat(),
                    "items": [{"product_id": str(self.prod_a2.id), "quantity": "1"}],
                },
            )
            self.assertEqual(r.status_code, 201)

        # Page 1 (limit 2)
        p1 = call_asgi(
            "GET",
            "/sales/",
            headers=self.headers_a(),
            query={"skip": "0", "limit": "2"},
        )
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(p1.json()["total"], 3)
        self.assertEqual(len(p1.json()["items"]), 2)

        # Date filter inclusive range 2026-12-05..2026-12-10 -> 2 sales
        df = call_asgi(
            "GET",
            "/sales/",
            headers=self.headers_a(),
            query={"date_from": "2026-12-05", "date_to": "2026-12-10"},
        )
        self.assertEqual(df.status_code, 200)
        self.assertEqual(df.json()["total"], 2)

        # Invalid date range -> 400
        bad = call_asgi(
            "GET",
            "/sales/",
            headers=self.headers_a(),
            query={"date_from": "2026-12-10", "date_to": "2026-12-01"},
        )
        self.assertEqual(bad.status_code, 400)

    def test_db_movement_sign_check_constraint(self):
        with SessionLocal() as s:
            s.add(
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a1.id,
                    movement_type="sale",
                    quantity=Decimal("5.00"),  # invalid: sale must be negative
                )
            )
            with self.assertRaises(IntegrityError):
                s.commit()
            s.rollback()

    def test_openapi_documents_sales_endpoints(self):
        resp = call_asgi("GET", "/openapi.json")
        self.assertEqual(resp.status_code, 200)
        spec = resp.json()
        paths = spec["paths"]
        self.assertIn("post", paths["/sales/"])
        self.assertIn("get", paths["/sales/"])
        self.assertIn("get", paths["/sales/{sale_id}"])
        self.assertIn("post", paths["/sales/{sale_id}/cancel"])


if __name__ == "__main__":
    unittest.main()

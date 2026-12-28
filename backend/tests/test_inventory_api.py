import asyncio
import json
import sys
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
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


class InventoryApiTestCase(unittest.TestCase):
    def setUp(self):
        self.db = SessionLocal()
        self.user_a_id = uuid.uuid4()
        self.user_b_id = uuid.uuid4()
        self.active_user_id = self.user_a_id

        self.business_a = Business(name=f"Inv Biz A {uuid.uuid4().hex[:6]}")
        self.business_b = Business(name=f"Inv Biz B {uuid.uuid4().hex[:6]}")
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
            name="Store A",
            is_active=True,
        )
        self.store_b = Store(
            business_id=self.business_b.id,
            name="Store B",
            is_active=True,
        )
        self.db.add_all([self.store_a, self.store_b])
        self.db.flush()

        self.prod_a1 = Product(
            business_id=self.business_a.id,
            sku=f"INV-A1-{uuid.uuid4().hex[:6]}",
            name="Arabica Coffee 250g",
            category="Beverages",
            unit="pack",
            cost_price=Decimal("200.00"),
            selling_price=Decimal("320.00"),
            is_active=True,
        )
        self.prod_a2 = Product(
            business_id=self.business_a.id,
            sku=f"INV-A2-{uuid.uuid4().hex[:6]}",
            name="Green Tea Box",
            category="Beverages",
            unit="box",
            cost_price=Decimal("80.00"),
            selling_price=Decimal("150.00"),
            low_stock_threshold=Decimal("15.00"),
            is_active=True,
        )
        self.prod_b1 = Product(
            business_id=self.business_b.id,
            sku=f"INV-B1-{uuid.uuid4().hex[:6]}",
            name="Other Tenant Item",
            unit="unit",
            selling_price=Decimal("50.00"),
            is_active=True,
        )
        self.db.add_all([self.prod_a1, self.prod_a2, self.prod_b1])
        self.db.commit()

        self._prev_overrides = dict(app.dependency_overrides)

        def override_user():
            return {
                "id": str(self.active_user_id),
                "email": "inv-test@stocksense.local",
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

    def test_opening_stock_creation_and_duplicate_protection(self):
        idem_key = f"open-{uuid.uuid4()}"
        body = {
            "product_id": str(self.prod_a1.id),
            "quantity": "50.00",
            "low_stock_threshold": "12.00",
            "notes": "Initial shelf count",
        }
        r1 = call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a({"Idempotency-Key": idem_key}),
            json_body=body,
        )
        self.assertEqual(r1.status_code, 201, r1.body)
        d1 = r1.json()
        self.assertEqual(Decimal(d1["current_stock"]), Decimal("50.00"))
        self.assertEqual(d1["movement"]["movement_type"], "opening_stock")
        self.assertEqual(d1["movement"]["created_by"], str(self.user_a_id))

        # Exact idempotent replay returns 200 OK with X-Idempotent-Replay header.
        r_replay = call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a({"Idempotency-Key": idem_key}),
            json_body=body,
        )
        self.assertEqual(r_replay.status_code, 200, r_replay.body)
        self.assertEqual(r_replay.headers.get("x-idempotent-replay"), "true")
        self.assertEqual(r_replay.json()["movement"]["id"], d1["movement"]["id"])

        # Second opening stock with a NEW key is rejected (409).
        r_dup = call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "10.00"},
        )
        self.assertEqual(r_dup.status_code, 409)

        # Low-stock threshold persisted on product.
        item = call_asgi("GET", f"/inventory/{self.prod_a1.id}", headers=self.headers_a())
        self.assertEqual(item.status_code, 200)
        self.assertEqual(Decimal(item.json()["low_stock_threshold"]), Decimal("12.00"))

    def test_stock_in_and_idempotency(self):
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "10"},
        )
        key = f"si-{uuid.uuid4()}"
        body = {
            "product_id": str(self.prod_a1.id),
            "quantity": "25",
            "reference": "PO-1042",
            "notes": "Morning supplier delivery",
        }
        r1 = call_asgi(
            "POST",
            "/inventory/stock-in",
            headers=self.headers_a({"Idempotency-Key": key}),
            json_body=body,
        )
        self.assertEqual(r1.status_code, 201, r1.body)
        self.assertEqual(Decimal(r1.json()["current_stock"]), Decimal("35.00"))
        self.assertEqual(r1.json()["movement"]["movement_type"], "stock_in")

        # Duplicate replay does not double-add stock.
        r2 = call_asgi(
            "POST",
            "/inventory/stock-in",
            headers=self.headers_a({"Idempotency-Key": key}),
            json_body=body,
        )
        self.assertEqual(r2.status_code, 200)
        self.assertEqual(Decimal(r2.json()["current_stock"]), Decimal("35.00"))

        # Same key with different payload -> 409.
        r3 = call_asgi(
            "POST",
            "/inventory/stock-in",
            headers=self.headers_a({"Idempotency-Key": key}),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "30"},
        )
        self.assertEqual(r3.status_code, 409)

    def test_damage_loss_and_manual_adjustments(self):
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "20"},
        )
        # Damage (-3) -> 17
        r_dmg = call_asgi(
            "POST",
            "/inventory/adjustments",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "movement_type": "damage",
                "quantity": "3",
                "notes": "Broken seal",
            },
        )
        self.assertEqual(r_dmg.status_code, 201, r_dmg.body)
        self.assertEqual(Decimal(r_dmg.json()["movement"]["quantity"]), Decimal("-3.00"))
        self.assertEqual(Decimal(r_dmg.json()["current_stock"]), Decimal("17.00"))

        # Loss (-2) -> 15
        r_loss = call_asgi(
            "POST",
            "/inventory/adjustments",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "movement_type": "loss",
                "quantity": "2",
                "notes": "Shrinkage during audit",
            },
        )
        self.assertEqual(r_loss.status_code, 201)
        self.assertEqual(Decimal(r_loss.json()["current_stock"]), Decimal("15.00"))

        # Adjustment in (+5) -> 20
        r_in = call_asgi(
            "POST",
            "/inventory/adjustments",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "movement_type": "adjustment_in",
                "quantity": "5",
                "notes": "Found extra units in backroom",
            },
        )
        self.assertEqual(r_in.status_code, 201)
        self.assertEqual(Decimal(r_in.json()["current_stock"]), Decimal("20.00"))

        # Adjustment out (-4) -> 16
        r_out = call_asgi(
            "POST",
            "/inventory/adjustments",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "movement_type": "adjustment_out",
                "quantity": "4",
                "notes": "Cycle count correction",
            },
        )
        self.assertEqual(r_out.status_code, 201)
        self.assertEqual(Decimal(r_out.json()["current_stock"]), Decimal("16.00"))

        # Outbound exceeding stock (17 > 16) -> 409
        r_over = call_asgi(
            "POST",
            "/inventory/adjustments",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "movement_type": "adjustment_out",
                "quantity": "17",
                "notes": "Too large deduction",
            },
        )
        self.assertEqual(r_over.status_code, 409)

    def test_sales_integration_deduction_cancellation_and_returns(self):
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "10"},
        )
        # Sale deducts 4 -> stock 6
        sale = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_a1.id), "quantity": "4"}]},
        )
        self.assertEqual(sale.status_code, 201, sale.body)
        sale_id = sale.json()["id"]
        self.assertEqual(sale.json()["movements"][0]["created_by"], str(self.user_a_id))

        bal1 = call_asgi("GET", f"/inventory/{self.prod_a1.id}", headers=self.headers_a())
        self.assertEqual(Decimal(bal1.json()["current_stock"]), Decimal("6.00"))

        # Non-restocked return does NOT increase stock (remains 6).
        r_no_restock = call_asgi(
            "POST",
            "/inventory/returns",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "sale_id": sale_id,
                "quantity": "1",
                "restocked": False,
                "notes": "Opened package discarded",
            },
        )
        self.assertEqual(r_no_restock.status_code, 201, r_no_restock.body)
        self.assertIsNone(r_no_restock.json()["movement"])
        self.assertEqual(Decimal(r_no_restock.json()["current_stock"]), Decimal("6.00"))

        # Restocked return (+2) increases stock to 8.
        r_restock = call_asgi(
            "POST",
            "/inventory/returns",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "sale_id": sale_id,
                "quantity": "2",
                "restocked": True,
                "notes": "Unopened return",
            },
        )
        self.assertEqual(r_restock.status_code, 201, r_restock.body)
        self.assertEqual(r_restock.json()["movement"]["movement_type"], "sale_return")
        self.assertEqual(Decimal(r_restock.json()["current_stock"]), Decimal("8.00"))

        # Over-return (3 > remaining 2) rejected with 409.
        r_over = call_asgi(
            "POST",
            "/inventory/returns",
            headers=self.headers_a(),
            json_body={
                "product_id": str(self.prod_a1.id),
                "sale_id": sale_id,
                "quantity": "3",
                "restocked": True,
            },
        )
        self.assertEqual(r_over.status_code, 409)

        # Cancel a separate sale and verify stock restoration + created_by.
        sale2 = call_asgi(
            "POST",
            "/sales/",
            headers=self.headers_a(),
            json_body={"items": [{"product_id": str(self.prod_a1.id), "quantity": "3"}]},
        )
        self.assertEqual(sale2.status_code, 201)
        cancelled = call_asgi(
            "POST",
            f"/sales/{sale2.json()['id']}/cancel",
            headers=self.headers_a(),
        )
        self.assertEqual(cancelled.status_code, 200)
        return_mv = [m for m in cancelled.json()["movements"] if m["movement_type"] == "return"]
        self.assertEqual(len(return_mv), 1)
        self.assertEqual(return_mv[0]["created_by"], str(self.user_a_id))

        bal2 = call_asgi("GET", f"/inventory/{self.prod_a1.id}", headers=self.headers_a())
        self.assertEqual(Decimal(bal2.json()["current_stock"]), Decimal("8.00"))

    def test_concurrent_stock_updates_prevent_negative_stock(self):
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "5"},
        )

        # 5 concurrent outbound adjustments of 2 against stock 5 -> strictly 2 succeed, 3 return 409.
        def adjust_worker(_idx: int) -> int:
            return call_asgi(
                "POST",
                "/inventory/adjustments",
                headers=self.headers_a(),
                json_body={
                    "product_id": str(self.prod_a1.id),
                    "movement_type": "adjustment_out",
                    "quantity": "2",
                    "notes": "Concurrent deduction test",
                },
            ).status_code

        with ThreadPoolExecutor(max_workers=5) as pool:
            statuses = list(pool.map(adjust_worker, range(5)))

        self.assertEqual(statuses.count(201), 2, statuses)
        self.assertEqual(statuses.count(409), 3, statuses)

        bal = call_asgi("GET", f"/inventory/{self.prod_a1.id}", headers=self.headers_a())
        self.assertEqual(Decimal(bal.json()["current_stock"]), Decimal("1.00"))

    def test_transaction_rollback_on_failure(self):
        with patch("app.services.inventory.AuditLog", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                call_asgi(
                    "POST",
                    "/inventory/opening-stock",
                    headers=self.headers_a(),
                    json_body={"product_id": str(self.prod_a1.id), "quantity": "25"},
                )

        # Verify zero movements persisted.
        with SessionLocal() as s:
            count = (
                s.query(InventoryMovement)
                .filter(InventoryMovement.business_id == self.business_a.id)
                .count()
            )
            self.assertEqual(count, 0)

    def test_cross_business_and_invalid_product_isolation(self):
        # Missing product -> 404
        r_missing = call_asgi(
            "GET",
            f"/inventory/{uuid.uuid4()}",
            headers=self.headers_a(),
        )
        self.assertEqual(r_missing.status_code, 404)

        # Business A cannot read/mutate Business B's product.
        self.assertEqual(
            call_asgi(
                "POST",
                "/inventory/opening-stock",
                headers=self.headers_a(),
                json_body={"product_id": str(self.prod_b1.id), "quantity": "5"},
            ).status_code,
            404,
        )
        self.assertEqual(
            call_asgi(
                "GET",
                f"/inventory/{self.prod_b1.id}/history",
                headers=self.headers_a(),
            ).status_code,
            404,
        )
        # User A cannot impersonate Business B via X-Business-ID.
        self.assertEqual(
            call_asgi("GET", "/inventory/", headers=self.headers_b()).status_code,
            403,
        )

    def test_history_filtering_and_low_stock_detection(self):
        # prod_a1: stock 25 (healthy vs default threshold 10)
        # prod_a2: stock 12 (custom low_stock_threshold=15 -> LOW STOCK!)
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "20"},
        )
        call_asgi(
            "POST",
            "/inventory/stock-in",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a1.id), "quantity": "5"},
        )
        call_asgi(
            "POST",
            "/inventory/opening-stock",
            headers=self.headers_a(),
            json_body={"product_id": str(self.prod_a2.id), "quantity": "12"},
        )

        # Inventory list + search
        inv_list = call_asgi(
            "GET",
            "/inventory/",
            headers=self.headers_a(),
            query={"search": "Coffee"},
        )
        self.assertEqual(inv_list.status_code, 200)
        self.assertEqual(inv_list.json()["total"], 1)
        self.assertEqual(Decimal(inv_list.json()["items"][0]["current_stock"]), Decimal("25.00"))
        self.assertEqual(inv_list.json()["items"][0]["stock_status"], "healthy")

        # Low stock detects prod_a2 (12 <= custom 15), excludes prod_a1 (25 > 10).
        low = call_asgi(
            "GET",
            "/inventory/low-stock",
            headers=self.headers_a(),
            query={"threshold": "10"},
        )
        self.assertEqual(low.status_code, 200, low.body)
        self.assertEqual(low.json()["total"], 1)
        self.assertEqual(low.json()["items"][0]["product_id"], str(self.prod_a2.id))
        self.assertEqual(low.json()["items"][0]["stock_status"], "low_stock")

        # History filtered by movement_type=stock_in returns only 1 row.
        hist = call_asgi(
            "GET",
            f"/inventory/{self.prod_a1.id}/history",
            headers=self.headers_a(),
            query={"movement_type": "stock_in"},
        )
        self.assertEqual(hist.status_code, 200)
        self.assertEqual(hist.json()["total"], 1)
        self.assertEqual(hist.json()["items"][0]["movement_type"], "stock_in")

    def test_db_opening_stock_partial_unique_index(self):
        with SessionLocal() as s:
            s.add(
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a1.id,
                    movement_type="opening_stock",
                    quantity=Decimal("10.00"),
                )
            )
            s.commit()
            s.add(
                InventoryMovement(
                    business_id=self.business_a.id,
                    store_id=self.store_a.id,
                    product_id=self.prod_a1.id,
                    movement_type="opening_stock",
                    quantity=Decimal("5.00"),
                )
            )
            with self.assertRaises(IntegrityError):
                s.commit()
            s.rollback()

    def test_openapi_documents_inventory_endpoints(self):
        spec = call_asgi("GET", "/openapi.json").json()
        paths = spec["paths"]
        for path in (
            "/inventory/opening-stock",
            "/inventory/stock-in",
            "/inventory/adjustments",
            "/inventory/returns",
            "/inventory/low-stock",
            "/inventory/",
            "/inventory/{product_id}",
            "/inventory/{product_id}/history",
        ):
            self.assertIn(path, paths, f"Missing OpenAPI path {path}")


if __name__ == "__main__":
    unittest.main()

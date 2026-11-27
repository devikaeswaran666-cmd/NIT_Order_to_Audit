import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta

from app import create_app
from app.db import get_db
from app.inventory_intelligence import (
    create_stock_count,
    get_inventory_workspace,
    receive_material_lot,
    review_stock_count,
)
from app.production_intelligence import get_production_workspace, record_production_run


class InventoryIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "inventory-intelligence-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "inventory.sqlite3"),
                "DEMO_PASSWORD": "TestPassword123!",
            }
        )
        self.client = self.app.test_client()
        with self.app.app_context():
            db = get_db()
            self.users = {
                row["username"]: row["id"]
                for row in db.execute("SELECT id, username FROM users")
            }
            self.product_id = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES ('MUR-200', 'Murukku', '200g', 5000, 500, '2026-01-01')
                """
            ).lastrowid
            self.material_id = db.execute(
                """
                INSERT INTO raw_materials
                    (sku, name, unit, purchase_price_paise, created_at)
                VALUES ('FLOUR', 'Flour', 'kg', 4500, '2026-01-01')
                """
            ).lastrowid
            db.execute(
                """
                INSERT INTO bom_items
                    (product_id, raw_material_id, planned_quantity_milliunits,
                     expected_good_packets, created_by, created_at)
                VALUES (?, ?, 10000, 200, ?, '2026-01-01')
                """,
                (self.product_id, self.material_id, self.users["production_supervisor"]),
            )
            db.execute(
                """
                INSERT INTO material_stock_ledger
                    (raw_material_id, quantity_milliunits, source_type,
                     notes, created_at)
                VALUES (?, 100000, 'opening', 'Untracked opening balance', '2026-01-01')
                """,
                (self.material_id,),
            )
            db.commit()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, username):
        return self.client.post(
            "/auth/login",
            data={"username": username, "password": "TestPassword123!"},
            follow_redirects=True,
        )

    def receive(
        self, lot_number, expiry, quantity="10", received=None, material_id=None
    ):
        return receive_material_lot(
            {
                "raw_material_id": material_id or self.material_id,
                "quantity": quantity,
                "unit_price": "46.25",
                "received_at": (received or date.today()).isoformat(),
                "expires_on": expiry.isoformat(),
                "supplier_name": "Benchmark Supplier",
                "purchase_number": f"PUR-{lot_number}",
                "lot_number": lot_number,
            },
            self.users["factory_admin"],
        )

    def production_payload(self, quantity="5"):
        return {
            "client_run_id": str(uuid.uuid4()),
            "product_id": self.product_id,
            "expected_good_packets": 200,
            "actual_good_packets": 188,
            "materials": [{"material_id": self.material_id, "quantity": quantity}],
        }

    def test_receipt_posts_purchase_lot_ledger_and_audit_atomically(self):
        with self.app.app_context():
            lot_id = self.receive("LOT-001", date.today() + timedelta(days=30))
            db = get_db()
            lot = db.execute(
                """
                SELECT l.lot_number, l.received_quantity_milliunits,
                       p.purchase_number, pi.unit_price_paise,
                       ledger.quantity_milliunits, m.purchase_price_paise
                FROM material_lots l
                JOIN material_purchases p ON p.id = l.purchase_id
                JOIN material_purchase_items pi ON pi.id = l.purchase_item_id
                JOIN material_stock_ledger ledger ON ledger.id = l.receipt_ledger_id
                JOIN raw_materials m ON m.id = l.raw_material_id
                WHERE l.id = ?
                """,
                (lot_id,),
            ).fetchone()
            audit = db.execute(
                """
                SELECT COUNT(*) FROM audit_events
                WHERE action = 'inventory.material_lot_received'
                  AND entity_id = ?
                """,
                (str(lot_id),),
            ).fetchone()[0]

        self.assertEqual(lot["lot_number"], "LOT-001")
        self.assertEqual(lot["purchase_number"], "PUR-LOT-001")
        self.assertEqual(lot["received_quantity_milliunits"], 10000)
        self.assertEqual(lot["unit_price_paise"], 4625)
        self.assertEqual(lot["quantity_milliunits"], 10000)
        self.assertEqual(lot["purchase_price_paise"], 4625)
        self.assertEqual(audit, 1)

    def test_expired_lots_are_skipped_and_eligible_lots_issue_fefo(self):
        with self.app.app_context():
            expired = self.receive(
                "LOT-EXPIRED",
                date.today() - timedelta(days=1),
                received=date.today() - timedelta(days=10),
            )
            later = self.receive("LOT-LATER", date.today() + timedelta(days=30))
            sooner = self.receive("LOT-SOONER", date.today() + timedelta(days=10))
            run = record_production_run(
                self.production_payload("15"),
                self.users["production_supervisor"],
            )
            issues = get_db().execute(
                """
                SELECT l.lot_number, i.quantity_milliunits
                FROM material_lot_issues i
                JOIN material_lots l ON l.id = i.lot_id
                WHERE i.production_run_id = ?
                ORDER BY i.id
                """,
                (run["id"],),
            ).fetchall()
            workspace = get_inventory_workspace()
            lot_ids = {row["lot_number"]: row["id"] for row in get_db().execute(
                "SELECT id, lot_number FROM material_lots"
            )}

        self.assertEqual([row["lot_number"] for row in issues], ["LOT-SOONER", "LOT-LATER"])
        self.assertEqual([row["quantity_milliunits"] for row in issues], [10000, 5000])
        self.assertNotIn(expired, [lot_ids[row["lot_number"]] for row in issues])
        self.assertIn(later, [lot_ids[row["lot_number"]] for row in issues])
        self.assertTrue(any(lot["lot_number"] == "LOT-EXPIRED" and lot["expiry_status"] == "expired" for lot in workspace["lots"]))
        self.assertEqual(len(workspace["recall_traces"]), 2)

    def test_expired_only_tracked_stock_cannot_be_consumed(self):
        with self.app.app_context():
            db = get_db()
            product_id = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES ('SPICE-200', 'Spice Murukku', '200g', 5000, 500, '2026-01-01')
                """
            ).lastrowid
            material_id = db.execute(
                """
                INSERT INTO raw_materials
                    (sku, name, unit, purchase_price_paise, created_at)
                VALUES ('SPICE', 'Spice mix', 'kg', 9000, '2026-01-01')
                """
            ).lastrowid
            db.execute(
                """
                INSERT INTO bom_items
                    (product_id, raw_material_id, planned_quantity_milliunits,
                     expected_good_packets, created_by, created_at)
                VALUES (?, ?, 1000, 200, ?, '2026-01-01')
                """,
                (product_id, material_id, self.users["production_supervisor"]),
            )
            db.commit()
            self.receive(
                "LOT-ONLY-EXPIRED",
                date.today() - timedelta(days=1),
                received=date.today() - timedelta(days=10),
                material_id=material_id,
            )
            with self.assertRaisesRegex(ValueError, "non-expired lots and untracked stock"):
                record_production_run(
                    {
                        "client_run_id": str(uuid.uuid4()),
                        "product_id": product_id,
                        "expected_good_packets": 200,
                        "actual_good_packets": 188,
                        "materials": [{"material_id": material_id, "quantity": "1"}],
                    },
                    self.users["production_supervisor"],
                )
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM production_runs WHERE product_id = ?",
                    (product_id,),
                ).fetchone()[0],
                0,
            )

    def test_stock_count_requires_independent_review_and_posts_ledger_adjustment(self):
        with self.app.app_context():
            count_id = create_stock_count(
                {
                    "stock_type": "raw_material",
                    "item_id": self.material_id,
                    "quantity": "95",
                    "notes": "Closing count",
                },
                self.users["production_supervisor"],
            )
            with self.assertRaisesRegex(ValueError, "different authorized user"):
                review_stock_count(count_id, self.users["production_supervisor"])
            self.assertEqual(
                get_db().execute(
                    "SELECT SUM(quantity_milliunits) FROM material_stock_ledger WHERE raw_material_id = ?",
                    (self.material_id,),
                ).fetchone()[0],
                100000,
            )
            status = review_stock_count(count_id, self.users["factory_admin"])
            balance = get_db().execute(
                "SELECT SUM(quantity_milliunits) FROM material_stock_ledger WHERE raw_material_id = ?",
                (self.material_id,),
            ).fetchone()[0]
            row = get_db().execute(
                "SELECT status, difference FROM stock_reconciliations WHERE id = ?",
                (count_id,),
            ).fetchone()

        self.assertEqual(status, "adjusted")
        self.assertEqual(balance, 95000)
        self.assertEqual(row["status"], "adjusted")
        self.assertEqual(row["difference"], -5000)

    def test_negative_reconciliation_updates_tracked_lot_balance(self):
        with self.app.app_context():
            self.receive("LOT-COUNT", date.today() + timedelta(days=30))
            count_id = create_stock_count(
                {
                    "stock_type": "raw_material",
                    "item_id": self.material_id,
                    "quantity": "105",
                },
                self.users["production_supervisor"],
            )
            review_stock_count(count_id, self.users["factory_admin"])
            db = get_db()
            lot_balance = get_inventory_workspace()["lots"][0]["remaining_milliunits"]
            material_balance = db.execute(
                "SELECT SUM(quantity_milliunits) FROM material_stock_ledger WHERE raw_material_id = ?",
                (self.material_id,),
            ).fetchone()[0]

        self.assertEqual(lot_balance, 5000)
        self.assertEqual(material_balance, 105000)

    def test_stale_count_must_be_repeated_before_review(self):
        with self.app.app_context():
            count_id = create_stock_count(
                {
                    "stock_type": "raw_material",
                    "item_id": self.material_id,
                    "quantity": "95",
                },
                self.users["production_supervisor"],
            )
            db = get_db()
            db.execute(
                """
                INSERT INTO material_stock_ledger (
                    raw_material_id, quantity_milliunits, source_type, created_at
                )
                VALUES (?, 1000, 'purchase', '2026-01-02')
                """,
                (self.material_id,),
            )
            db.commit()
            with self.assertRaisesRegex(ValueError, "Stock changed after this count"):
                review_stock_count(count_id, self.users["factory_admin"])

    def test_inventory_permissions_and_page_data_are_role_protected(self):
        self.login("accountant")
        response = self.client.get("/inventory/intelligence")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Live stock flow", response.data)
        self.assertIn(b"Stock reconciliation assistant", response.data)
        self.assertIn(b"Batch recall navigator", response.data)
        self.assertNotIn(b"Record purchase lot receipt", response.data)
        denied = self.client.post("/inventory/api/stock-counts", json={})
        self.assertEqual(denied.status_code, 403)

        self.client.post("/auth/logout")
        self.login("sales_a")
        self.assertEqual(self.client.get("/inventory/intelligence").status_code, 403)

    def test_internship_production_inventory_benchmark_reconciles(self):
        with self.app.app_context():
            db = get_db()
            materials = {}
            for sku, name, unit, price, opening in (
                ("OIL", "Oil", "litre", 12000, 30000),
                ("SPICE", "Spice mix", "kg", 30000, 5000),
                ("POUCH", "Pouches", "pieces", 100, 500000),
                ("CARTON", "Cartons", "pieces", 500, 30000),
            ):
                material_id = db.execute(
                    """
                    INSERT INTO raw_materials
                        (sku, name, unit, purchase_price_paise, created_at)
                    VALUES (?, ?, ?, ?, '2026-01-01')
                    """,
                    (sku, name, unit, price),
                ).lastrowid
                materials[name] = material_id
                db.execute(
                    """
                    INSERT INTO material_stock_ledger
                        (raw_material_id, quantity_milliunits, source_type,
                         notes, created_at)
                    VALUES (?, ?, 'opening', 'Benchmark opening stock', '2026-01-01')
                    """,
                    (material_id, opening),
                )
                db.execute(
                    """
                    INSERT INTO bom_items
                        (product_id, raw_material_id, planned_quantity_milliunits,
                         expected_good_packets, created_by, created_at)
                    VALUES (?, ?, ?, 200, ?, '2026-01-01')
                    """,
                    (
                        self.product_id,
                        material_id,
                        {
                            "Oil": 10000,
                            "Spice mix": 1200,
                            "Pouches": 200000,
                            "Cartons": 10000,
                        }[name],
                        self.users["production_supervisor"],
                    ),
                )
            db.execute(
                """
                UPDATE bom_items
                SET planned_quantity_milliunits = 40000
                WHERE product_id = ? AND raw_material_id = ?
                """,
                (self.product_id, self.material_id),
            )
            db.execute(
                """
                INSERT INTO finished_goods_stock_ledger
                    (product_id, quantity_packets, source_type, notes, created_at)
                VALUES (?, 50, 'opening', 'Benchmark finished stock', '2026-01-01')
                """,
                (self.product_id,),
            )
            db.commit()
            self.receive(
                "FLOUR-PURCHASE-60KG",
                date.today() + timedelta(days=180),
                quantity="60",
                material_id=self.material_id,
            )
            run = record_production_run(
                {
                    "client_run_id": str(uuid.uuid4()),
                    "product_id": self.product_id,
                    "expected_good_packets": 200,
                    "actual_good_packets": 188,
                    "damaged_packets": 6,
                    "materials": [
                        {"material_id": self.material_id, "quantity": "40"},
                        {"material_id": materials["Oil"], "quantity": "10.5"},
                        {"material_id": materials["Spice mix"], "quantity": "1.2"},
                        {"material_id": materials["Pouches"], "quantity": "194"},
                        {"material_id": materials["Cartons"], "quantity": "9"},
                    ],
                },
                self.users["production_supervisor"],
            )
            stock = {
                row["name"]: row["balance"]
                for row in db.execute(
                    """
                    SELECT m.name, SUM(l.quantity_milliunits) AS balance
                    FROM raw_materials m
                    JOIN material_stock_ledger l ON l.raw_material_id = m.id
                    GROUP BY m.id
                    """
                )
            }
            finished = db.execute(
                """
                SELECT SUM(quantity_packets) FROM finished_goods_stock_ledger
                WHERE product_id = ?
                """,
                (self.product_id,),
            ).fetchone()[0]
            fingerprint = get_production_workspace(run["id"])["selected_run"]

        self.assertEqual(
            stock,
            {
                "Flour": 120000,
                "Oil": 19500,
                "Spice mix": 3800,
                "Pouches": 306000,
                "Cartons": 21000,
            },
        )
        self.assertEqual(finished, 238)
        self.assertEqual(fingerprint["yield_percent"], 94)
        oil = next(row for row in fingerprint["materials"] if row["name"] == "Oil")
        self.assertEqual(oil["variance_percent"], 5)

    def test_receipt_and_stock_count_routes_persist_real_transactions(self):
        self.login("factory_admin")
        receipt = self.client.post(
            "/inventory/api/lots",
            json={
                "raw_material_id": self.material_id,
                "quantity": "12.5",
                "unit_price": "45.75",
                "received_at": date.today().isoformat(),
                "expires_on": (date.today() + timedelta(days=60)).isoformat(),
                "supplier_name": "Route Supplier",
                "purchase_number": "ROUTE-PUR-001",
                "lot_number": "ROUTE-LOT-001",
            },
        )
        self.assertEqual(receipt.status_code, 201)
        self.client.post("/auth/logout")
        self.login("production_supervisor")
        count = self.client.post(
            "/inventory/api/stock-counts",
            json={
                "stock_type": "raw_material",
                "item_id": self.material_id,
                "quantity": "110",
                "notes": "Route count",
            },
        )
        self.assertEqual(count.status_code, 201)
        self.client.post("/auth/logout")
        self.login("factory_admin")
        review = self.client.post(
            f"/inventory/api/stock-counts/{count.get_json()['id']}/review",
            json={},
        )
        self.assertEqual(review.status_code, 200)
        self.assertEqual(review.get_json()["status"], "adjusted")


if __name__ == "__main__":
    unittest.main()

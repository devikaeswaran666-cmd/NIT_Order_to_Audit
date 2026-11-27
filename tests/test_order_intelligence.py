import os
import tempfile
import unittest
import uuid
from datetime import date, timedelta

from app import create_app
from app.db import get_db, init_db
from app.production_intelligence import create_bom_version, review_bom_version


class OrderIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "order-intelligence-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "orders.sqlite3"),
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
            self.customer_id = db.execute(
                """
                INSERT INTO customers (name, state, created_by, created_at)
                VALUES ('Retailer A', 'Tamil Nadu', ?, '2026-01-01')
                """,
                (self.users["sales_a"],),
            ).lastrowid
            self.interstate_customer_id = db.execute(
                """
                INSERT INTO customers (name, state, created_by, created_at)
                VALUES ('Distributor B', 'Karnataka', ?, '2026-01-01')
                """,
                (self.users["sales_a"],),
            ).lastrowid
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
                VALUES (?, ?, 40000, 200, ?, '2026-01-01')
                """,
                (self.product_id, self.material_id, self.users["production_supervisor"]),
            )
            db.execute(
                """
                INSERT INTO finished_goods_stock_ledger
                    (product_id, quantity_packets, source_type, notes, created_at)
                VALUES (?, 50, 'opening', 'Opening stock', '2026-01-01')
                """,
                (self.product_id,),
            )
            db.execute(
                """
                INSERT INTO material_stock_ledger
                    (raw_material_id, quantity_milliunits, source_type, notes, created_at)
                VALUES (?, 100000, 'opening', 'Opening stock', '2026-01-01')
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

    def test_workspace_uses_real_catalog_and_hides_mutations_from_auditor(self):
        self.login("accountant")

        response = self.client.get("/orders/intelligence")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Smart order promise", response.data)
        self.assertIn(b"Murukku", response.data)
        self.assertIn(b"Order intelligence", response.data)
        self.assertNotIn(b"Save production plan", response.data)
        self.assertNotIn(b"offlineOrderForm", response.data)

    def test_impact_uses_ledger_bom_gst_and_customer_balance(self):
        self.login("sales_a")
        response = self.client.post(
            "/orders/intelligence/api/impact",
            json={
                "product_id": self.product_id,
                "customer_id": self.customer_id,
                "quantity_packets": 150,
                "requested_by": date.today().isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["finished_goods"]["current_packets"], 50)
        self.assertEqual(result["production_packets_to_plan"], 100)
        self.assertEqual(result["materials"][0]["required_milliunits"], 20000)
        self.assertEqual(result["estimated_invoice"]["taxable_paise"], 750000)
        self.assertEqual(result["estimated_invoice"]["cgst_paise"], 18750)
        self.assertEqual(result["estimated_invoice"]["sgst_paise"], 18750)
        self.assertEqual(result["estimated_invoice"]["total_paise"], 787500)
        self.assertEqual(
            result["customer_outstanding"]["after_estimated_invoice_paise"], 787500
        )
        self.assertTrue(result["simulation_only"])

    def test_order_impact_uses_latest_independently_approved_bom_version(self):
        with self.app.app_context():
            draft_id = create_bom_version(
                {
                    "product_id": self.product_id,
                    "expected_good_packets": 200,
                    "notes": "Approved recipe update for impact test",
                    "materials": [{"material_id": self.material_id, "quantity": "50"}],
                },
                self.users["production_supervisor"],
            )
            review_bom_version(
                draft_id, self.users["factory_admin"], "approve", "Reviewed"
            )

        self.login("sales_a")
        response = self.client.post(
            "/orders/intelligence/api/impact",
            json={
                "product_id": self.product_id,
                "customer_id": self.customer_id,
                "quantity_packets": 150,
                "requested_by": date.today().isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        materials = response.get_json()["materials"]
        self.assertEqual(materials[0]["required_milliunits"], 25000)

    def test_interstate_customer_uses_igst_and_fractional_quantity_is_rejected(self):
        self.login("sales_a")
        response = self.client.post(
            "/orders/intelligence/api/impact",
            json={
                "product_id": self.product_id,
                "customer_id": self.interstate_customer_id,
                "quantity_packets": 1,
                "requested_by": date.today().isoformat(),
            },
        )

        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["estimated_invoice"]["type"], "IGST")
        self.assertEqual(result["estimated_invoice"]["igst_paise"], 250)
        self.assertEqual(result["estimated_invoice"]["cgst_paise"], 0)
        self.assertEqual(result["estimated_invoice"]["sgst_paise"], 0)

        invalid = self.client.post(
            "/orders/intelligence/api/impact",
            json={
                "product_id": self.product_id,
                "customer_id": self.customer_id,
                "quantity_packets": 1.5,
                "requested_by": date.today().isoformat(),
            },
        )
        self.assertEqual(invalid.status_code, 400)

    def test_planned_output_covers_existing_order_backlog_before_new_demand(self):
        target_date = date.today() + timedelta(days=3)
        with self.app.app_context():
            db = get_db()
            order_id = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES ('EXISTING-001', ?, ?, 'approved', '2026-01-01', '2026-01-01')
                """,
                (self.customer_id, self.users["sales_a"]),
            ).lastrowid
            db.execute(
                """
                INSERT INTO order_items
                    (order_id, product_id, quantity_packets, unit_price_paise,
                     gst_rate_basis_points)
                VALUES (?, ?, 100, 5000, 500)
                """,
                (order_id, self.product_id),
            )
            db.commit()

        self.login("production_supervisor")
        planned = self.client.post(
            "/orders/intelligence/plans",
            data={
                "product_id": self.product_id,
                "planned_packets": 100,
                "planned_for": target_date.isoformat(),
            },
        )
        self.assertEqual(planned.status_code, 302)

        response = self.client.post(
            "/orders/intelligence/api/impact",
            json={
                "product_id": self.product_id,
                "customer_id": self.customer_id,
                "quantity_packets": 50,
                "requested_by": target_date.isoformat(),
            },
        )
        result = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(result["promise"]["available_by_requested_date_packets"], 50)
        self.assertEqual(result["promise"]["fulfillment_date"], target_date.isoformat())
        self.assertTrue(result["promise"]["can_fulfill"])

        with self.app.app_context():
            audit = get_db().execute(
                """
                SELECT action FROM audit_events
                WHERE action = 'production.plan_created_for_order_promise'
                """
            ).fetchone()
        self.assertIsNotNone(audit)

    def test_multi_product_dispatch_is_counted_conservatively_for_conflicts(self):
        with self.app.app_context():
            db = get_db()
            second_product = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES ('SNACK-01', 'Snack', '100g', 2000, 500, '2026-01-01')
                """
            ).lastrowid
            order_id = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES ('MULTI-001', ?, ?, 'partially_dispatched', '2026-01-01', '2026-01-01')
                """,
                (self.customer_id, self.users["sales_a"]),
            ).lastrowid
            for product_id in (self.product_id, second_product):
                db.execute(
                    """
                    INSERT INTO order_items
                        (order_id, product_id, quantity_packets, unit_price_paise,
                         gst_rate_basis_points)
                    VALUES (?, ?, 100, 5000, 500)
                    """,
                    (order_id, product_id),
                )
            db.execute(
                """
                INSERT INTO dispatches (order_id, quantity_packets, dispatched_by, dispatched_at)
                VALUES (?, 120, ?, '2026-01-01')
                """,
                (order_id, self.users["factory_admin"]),
            )
            db.commit()

        self.login("owner")
        response = self.client.get("/orders/intelligence")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"multi-product order(s)", response.data)
        self.assertIn(b"Demand exceeds supply", response.data)

    def test_offline_sync_is_idempotent_and_keeps_order_pending_verification(self):
        self.login("sales_a")
        client_order_id = str(uuid.uuid4())
        payload = {
            "client_order_id": client_order_id,
            "customer_id": self.customer_id,
            "product_id": self.product_id,
            "quantity_packets": 15,
            "requested_by": date.today().isoformat(),
        }

        first = self.client.post("/orders/api/offline-vault/sync", json=payload)
        second = self.client.post("/orders/api/offline-vault/sync", json=payload)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 200)
        self.assertFalse(first.get_json()["duplicate"])
        self.assertTrue(second.get_json()["duplicate"])
        self.assertEqual(first.get_json()["order_id"], second.get_json()["order_id"])
        with self.app.app_context():
            db = get_db()
            orders = db.execute("SELECT status FROM orders").fetchall()
            saved_date = db.execute(
                """
                SELECT requested_by FROM offline_order_submissions
                WHERE user_id = ? AND client_order_id = ?
                """,
                (self.users["sales_a"], client_order_id),
            ).fetchone()
            audit = db.execute(
                """
                SELECT action FROM audit_events
                WHERE action = 'order.created_from_offline_vault'
                """
            ).fetchone()
        self.assertEqual(len(orders), 1)
        self.assertEqual(orders[0]["status"], "pending_verification")
        self.assertEqual(saved_date["requested_by"], payload["requested_by"])
        self.assertIsNotNone(audit)

    def test_offline_sync_and_plan_endpoints_enforce_roles(self):
        self.login("accountant")
        offline = self.client.post(
            "/orders/api/offline-vault/sync",
            json={
                "client_order_id": str(uuid.uuid4()),
                "customer_id": self.customer_id,
                "product_id": self.product_id,
                "quantity_packets": 5,
                "requested_by": date.today().isoformat(),
            },
        )
        plan = self.client.post(
            "/orders/intelligence/plans",
            data={
                "product_id": self.product_id,
                "planned_packets": 5,
                "planned_for": (date.today() + timedelta(days=1)).isoformat(),
            },
        )
        self.assertEqual(offline.status_code, 403)
        self.assertEqual(plan.status_code, 403)

    def test_existing_offline_vault_table_gets_additive_date_column(self):
        with self.app.app_context():
            db = get_db()
            db.execute("DROP TABLE offline_order_submissions")
            db.execute(
                """
                CREATE TABLE offline_order_submissions (
                    user_id INTEGER NOT NULL REFERENCES users(id),
                    client_order_id TEXT NOT NULL,
                    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
                    synced_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, client_order_id)
                )
                """
            )
            db.commit()
            init_db()
            columns = {
                row["name"]
                for row in db.execute(
                    "PRAGMA table_info(offline_order_submissions)"
                )
            }

        self.assertIn("requested_by", columns)


if __name__ == "__main__":
    unittest.main()

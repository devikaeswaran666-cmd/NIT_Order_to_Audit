import os
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app
from app.db import get_db, record_audit_event
from app.finance_intelligence import get_finance_workspace
from app.inventory_intelligence import receive_material_lot


class FinanceIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "finance-intelligence-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "finance.sqlite3"),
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
                VALUES ('Retailer A', 'Tamil Nadu', ?, ?)
                """,
                (self.users["sales_a"], date.today().isoformat()),
            ).lastrowid
            self.product_id = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES ('MUR-200', 'Murukku', '200g', 5000, 500, ?)
                """,
                (date.today().isoformat(),),
            ).lastrowid
            self.material_id = db.execute(
                """
                INSERT INTO raw_materials
                    (sku, name, unit, purchase_price_paise, created_at)
                VALUES ('FLOUR', 'Flour', 'kg', 4500, ?)
                """,
                (date.today().isoformat(),),
            ).lastrowid
            now = date.today().isoformat() + "T12:00:00+00:00"
            self.order_id = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES ('ORD-001', ?, ?, 'dispatched', ?, ?)
                """,
                (self.customer_id, self.users["sales_a"], now, now),
            ).lastrowid
            db.execute(
                """
                INSERT INTO order_items
                    (order_id, product_id, quantity_packets, unit_price_paise,
                     gst_rate_basis_points)
                VALUES (?, ?, 150, 5000, 500)
                """,
                (self.order_id, self.product_id),
            )
            self.invoice_id = db.execute(
                """
                INSERT INTO invoices
                    (invoice_number, order_id, taxable_amount_paise, cgst_paise,
                     sgst_paise, igst_paise, total_paise, issued_by, issued_at)
                VALUES ('INV-001', ?, 750000, 18750, 18750, 0, 787500, ?, ?)
                """,
                (self.order_id, self.users["factory_admin"], now),
            ).lastrowid
            db.execute(
                """
                INSERT INTO dispatches (order_id, quantity_packets, dispatched_by, dispatched_at)
                VALUES (?, 150, ?, ?)
                """,
                (self.order_id, self.users["factory_admin"], now),
            )
            db.execute(
                """
                INSERT INTO payments (order_id, amount_paise, reference, received_by, received_at)
                VALUES (?, 400000, 'PAY-001', ?, ?)
                """,
                (self.order_id, self.users["accountant"], now),
            )
            self.run_id = db.execute(
                """
                INSERT INTO production_runs (
                    run_number, product_id, expected_good_packets, actual_good_packets,
                    damaged_packets, labour_cost_paise, utilities_cost_paise,
                    supervisor_id, produced_at
                )
                VALUES ('RUN-001', ?, 200, 188, 6, 120000, 60000, ?, ?)
                """,
                (self.product_id, self.users["production_supervisor"], now),
            ).lastrowid
            db.execute(
                """
                INSERT INTO production_consumption (
                    production_run_id, raw_material_id, planned_quantity_milliunits,
                    actual_quantity_milliunits, unit_cost_paise
                )
                VALUES (?, ?, 40000, 40000, 4500)
                """,
                (self.run_id, self.material_id),
            )
            record_audit_event(
                db,
                self.users["factory_admin"],
                "order.approved",
                "order",
                self.order_id,
                {"status": "approved"},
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

    def test_cost_dna_uses_actual_saved_consumption_and_cost_records(self):
        with self.app.app_context():
            workspace = get_finance_workspace()
        product = workspace["cost_dna"]["products"][0]
        run = workspace["cost_dna"]["runs"][0]

        self.assertEqual(product["material_cost_paise"], 180000)
        self.assertEqual(product["labour_cost_paise"], 120000)
        self.assertEqual(product["utilities_cost_paise"], 60000)
        self.assertEqual(product["total_cost_paise"], 360000)
        self.assertEqual(product["good_packets"], 188)
        self.assertEqual(product["cost_per_good_packet_paise"], 1915)
        self.assertIsNone(product["overhead_cost_paise"])
        self.assertEqual(run["run_number"], "RUN-001")

    def test_credit_risk_and_invoice_difference_detector_use_real_values(self):
        with self.app.app_context():
            workspace = get_finance_workspace()
            db = get_db()
            missing_invoice = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES ('ORD-MISSING', ?, ?, 'invoiced', ?, ?)
                """,
                (
                    self.customer_id,
                    self.users["sales_a"],
                    date.today().isoformat(),
                    date.today().isoformat(),
                ),
            ).lastrowid
            db.execute(
                """
                INSERT INTO order_items
                    (order_id, product_id, quantity_packets, unit_price_paise,
                     gst_rate_basis_points)
                VALUES (?, ?, 10, 5000, 500)
                """,
                (missing_invoice, self.product_id),
            )
            db.commit()
            workspace = get_finance_workspace()

        customer = workspace["credit_risk"][0]
        self.assertEqual(customer["outstanding_paise"], 387500)
        self.assertEqual(customer["overdue_paise"], 0)
        self.assertEqual(customer["risk"], "watch")
        rows = {item["order_number"]: item for item in workspace["invoice_differences"]}
        self.assertEqual(rows["ORD-001"]["issues"], [])
        self.assertIn("no invoice record", rows["ORD-MISSING"]["issues"][0])
        self.assertEqual(workspace["alert_count"], 1)

    def test_credit_monitor_marks_invoice_older_than_30_days_high(self):
        with self.app.app_context():
            old_date = (date.today() - timedelta(days=40)).isoformat() + "T12:00:00+00:00"
            db = get_db()
            db.execute(
                "UPDATE invoices SET issued_at = ? WHERE id = ?",
                (old_date, self.invoice_id),
            )
            db.commit()
            customer = get_finance_workspace()["credit_risk"][0]

        self.assertEqual(customer["overdue_paise"], 387500)
        self.assertEqual(customer["risk"], "high")
        self.assertGreater(customer["oldest_unpaid_days"], 30)

    def test_evidence_vault_and_journey_replay_use_persisted_records(self):
        with self.app.app_context():
            lot_id = receive_material_lot(
                {
                    "raw_material_id": self.material_id,
                    "quantity": "10",
                    "unit_price": "45",
                    "received_at": date.today().isoformat(),
                    "expires_on": (date.today() + timedelta(days=30)).isoformat(),
                    "supplier_name": "Benchmark Supplier",
                    "purchase_number": "PUR-TRACE-001",
                    "lot_number": "LOT-TRACE-001",
                },
                self.users["factory_admin"],
            )
            db = get_db()
            db.execute(
                """
                INSERT INTO material_lot_issues
                    (lot_id, production_run_id, quantity_milliunits, issued_at)
                VALUES (?, ?, 1000, ?)
                """,
                (lot_id, self.run_id, date.today().isoformat()),
            )
            db.commit()
            workspace = get_finance_workspace(self.order_id)
        kinds = [item["kind"] for item in workspace["evidence"]]
        self.assertIn("Sales order", kinds)
        self.assertIn("GST invoice", kinds)
        self.assertIn("Dispatch", kinds)
        self.assertIn("Payment", kinds)
        self.assertIn("Audit event", kinds)
        lot_evidence = next(
            item
            for item in workspace["evidence"]
            if item["kind"] == "Tracked lot / purchase evidence"
        )
        self.assertIn("PUR-TRACE-001", lot_evidence["reference"])
        self.assertIn("RUN-001", lot_evidence["detail"])
        self.assertEqual(
            len(workspace["journey"]["events"]),
            len(workspace["evidence"]),
        )
        self.assertIn("not fabricated", workspace["journey"]["milestones_note"])

    def test_month_end_readiness_flags_missing_invoice_and_scores_by_failed_check(self):
        with self.app.app_context():
            db = get_db()
            order_id = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES ('ORD-READINESS', ?, ?, 'dispatched', ?, ?)
                """,
                (
                    self.customer_id,
                    self.users["sales_a"],
                    date.today().isoformat(),
                    date.today().isoformat(),
                ),
            ).lastrowid
            db.execute(
                """
                INSERT INTO order_items
                    (order_id, product_id, quantity_packets, unit_price_paise,
                     gst_rate_basis_points)
                VALUES (?, ?, 1, 5000, 500)
                """,
                (order_id, self.product_id),
            )
            db.commit()
            readiness = get_finance_workspace()["readiness"]

        self.assertGreaterEqual(readiness["issue_count"], 1)
        self.assertEqual(
            readiness["score"],
            max(0, 100 - 10 * readiness["issue_count"]),
        )
        self.assertTrue(any("no invoice record" in issue for issue in readiness["issues"]))
        self.assertIn("not a certification", readiness["basis"])

    def test_finance_workspace_is_read_only_and_role_protected(self):
        self.login("accountant")
        response = self.client.get("/finance/intelligence")
        self.assertEqual(response.status_code, 200)
        for heading in (
            b"Cost DNA analyzer",
            b"Customer credit risk monitor",
            b"Invoice difference detector",
            b"Audit evidence vault",
            b"Month-end audit readiness",
            b"Transaction journey replay",
        ):
            self.assertIn(heading, response.data)
        self.assertIn("₹19.15".encode(), response.data)
        self.client.post("/auth/logout")
        self.login("production_supervisor")
        self.assertEqual(self.client.get("/finance/intelligence").status_code, 403)


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest

from app import create_app
from app.db import get_db
from app.workspace_hub import WORKSPACE_MENUS


class DashboardWorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "workspace-hub-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "workspace.sqlite3"),
                "DEMO_PASSWORD": "TestPassword123!",
            }
        )
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, username):
        return self.client.post(
            "/auth/login",
            data={"username": username, "password": "TestPassword123!"},
            follow_redirects=True,
        )

    def test_sidebar_has_thirty_named_business_workspaces(self):
        self.login("owner")
        response = self.client.get("/dashboard")

        self.assertEqual(len(WORKSPACE_MENUS), 30)
        self.assertEqual(len({menu["key"] for menu in WORKSPACE_MENUS}), 30)
        self.assertEqual(response.status_code, 200)
        for menu in WORKSPACE_MENUS:
            self.assertIn(menu["label"].encode(), response.data)
        self.assertIn(b">Overview</span>", response.data)
        self.assertIn(b">Settings</span>", response.data)
        self.assertIn(b"sidebar-scroll", response.data)
        self.assertIn(b"sidebar-collapse", response.data)

    def test_each_workspace_route_renders_its_own_page(self):
        self.login("owner")

        for menu in WORKSPACE_MENUS:
            response = self.client.get(menu["href"])
            with self.subTest(page=menu["key"]):
                self.assertEqual(response.status_code, 200)
                self.assertIn(menu["label"].encode(), response.data)
                if menu["key"] not in ("factory_overview", "order_intelligence"):
                    self.assertIn(b"LIVE APPLICATION RECORDS", response.data)
                    self.assertIn(b"data-workspace-filter", response.data)

    def test_salesman_order_views_are_scoped_and_finance_remains_protected(self):
        self.login("sales_a")
        response = self.client.get("/workspace/order-management")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get("/workspace/gst-invoice-centre").status_code,
            403,
        )

    def test_finished_goods_workspace_uses_live_ledger_data(self):
        with self.app.app_context():
            db = get_db()
            product_id = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES ('MUR-200', 'Murukku', '200g', 5000, 500, '2026-01-01')
                """
            ).lastrowid
            db.execute(
                """
                INSERT INTO finished_goods_stock_ledger
                    (product_id, quantity_packets, source_type, notes, created_at)
                VALUES (?, 238, 'production', 'Saved benchmark output', '2026-01-02')
                """,
                (product_id,),
            )
            db.commit()
        self.login("owner")
        response = self.client.get("/workspace/finished-goods-inventory")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"238", response.data)
        self.assertIn(b"Murukku", response.data)


if __name__ == "__main__":
    unittest.main()

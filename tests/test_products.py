import os
import tempfile
import unittest

from app import create_app
from app.db import get_db


class ProductCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "product-catalog-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "products.sqlite3"),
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

    def test_product_link_is_available_across_authenticated_workspaces(self):
        self.login("owner")
        paths = (
            "/dashboard",
            "/orders/intelligence",
            "/production/intelligence",
            "/inventory/intelligence",
            "/finance/intelligence",
            "/profile",
        )
        for path in paths:
            response = self.client.get(path)
            with self.subTest(path=path):
                self.assertEqual(response.status_code, 200)
                self.assertIn(b'href="/products/"', response.data)
                self.assertIn(b"Add product", response.data)

    def test_product_creation_saves_catalog_values_and_audit_event(self):
        self.login("owner")
        response = self.client.post(
            "/products/",
            data={
                "sku": " mur-200 ",
                "name": "Murukku",
                "pack_size": "200g",
                "selling_price": "125.99",
                "gst_rate": "18.00",
            },
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Murukku was added to the product catalog.", response.data)
        with self.app.app_context():
            product = get_db().execute(
                """
                SELECT id, sku, name, pack_size, selling_price_paise,
                       gst_rate_basis_points, active
                FROM products WHERE sku = 'MUR-200'
                """
            ).fetchone()
            audit = get_db().execute(
                """
                SELECT action, entity_type, entity_id
                FROM audit_events
                WHERE action = 'catalog.product_created'
                """
            ).fetchone()

        self.assertEqual(product["name"], "Murukku")
        self.assertEqual(product["pack_size"], "200g")
        self.assertEqual(product["selling_price_paise"], 12599)
        self.assertEqual(product["gst_rate_basis_points"], 1800)
        self.assertEqual(product["active"], 1)
        self.assertEqual(audit["entity_type"], "product")
        self.assertEqual(audit["entity_id"], str(product["id"]))

    def test_duplicate_sku_and_invalid_gst_are_rejected(self):
        self.login("owner")
        product = {
            "sku": "SNACK-1",
            "name": "Snack",
            "pack_size": "100g",
            "selling_price": "25.00",
            "gst_rate": "5.00",
        }
        self.client.post("/products/", data=product)
        duplicate = self.client.post(
            "/products/",
            data={**product, "name": "Another snack"},
        )
        invalid_gst = self.client.post(
            "/products/",
            data={**product, "sku": "SNACK-2", "gst_rate": "100.01"},
        )

        self.assertEqual(duplicate.status_code, 200)
        self.assertIn(b"That SKU is already in use.", duplicate.data)
        self.assertEqual(invalid_gst.status_code, 200)
        self.assertIn(b"Number must be between 0 and 100.", invalid_gst.data)
        with self.app.app_context():
            count = get_db().execute("SELECT COUNT(*) FROM products").fetchone()[0]
        self.assertEqual(count, 1)

    def test_only_factory_admin_and_owner_can_manage_products(self):
        self.login("sales_a")
        self.assertEqual(self.client.get("/products/").status_code, 403)
        dashboard = self.client.get("/dashboard")
        self.assertNotIn(b'href="/products/"', dashboard.data)

        self.client.post("/auth/logout")
        self.login("factory_admin")
        self.assertEqual(self.client.get("/products/").status_code, 200)
        self.assertIn(b'href="/products/"', self.client.get("/dashboard").data)


if __name__ == "__main__":
    unittest.main()

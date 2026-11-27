import json
import os
import re
import sqlite3
import tempfile
import unittest

from werkzeug.security import check_password_hash

from app import create_app
from app.auth import role_required
from app.db import DEMO_USERS, get_db, get_password_hash
from app.factory_lab import FACTORY_CHALLENGES


class AuthenticationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        database_path = os.path.join(self.temp_dir.name, "test.sqlite3")
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "test-key",
                "DATABASE": database_path,
                "DEMO_PASSWORD": "TestPassword123!",
            }
        )
        self.client = self.app.test_client()

        @self.app.get("/test/owner-only")
        @role_required("owner")
        def owner_only():
            return "owner-only content"

    def tearDown(self):
        self.temp_dir.cleanup()

    def login(self, username, password="TestPassword123!"):
        return self.client.post(
            "/auth/login",
            data={"username": username, "password": password},
            follow_redirects=True,
        )

    def test_database_seeds_each_role(self):
        with self.app.app_context():
            rows = get_db().execute("SELECT username, role FROM users").fetchall()
            seeded = {(row["username"], row["role"]) for row in rows}

        self.assertEqual(seeded, {(username, role) for username, _, role in DEMO_USERS})

    def test_valid_login_opens_protected_workspace(self):
        response = self.login("sales_a")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Good day, Salesman!", response.data)
        self.assertIn(b"Salesman", response.data)

    def test_login_page_has_refreshed_design_and_accessible_theme_toggle(self):
        response = self.client.get("/auth/login")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Make every order", response.data)
        self.assertIn(b"SECURE SIGN IN", response.data)
        self.assertIn(b"theme-toggle", response.data)
        self.assertIn(b"app-shell.js", response.data)
        stylesheet = self.client.get("/static/css/app.css")
        shell_script = self.client.get("/static/js/app-shell.js")
        self.assertEqual(stylesheet.status_code, 200)
        self.assertIn(b"--navy: #080b1c", stylesheet.data)
        self.assertIn(b"--violet: #713ceb", stylesheet.data)
        self.assertIn(b"--cosmic-cyan: #31d9e8", stylesheet.data)
        self.assertIn(b"--teal: #13c9a5", stylesheet.data)
        self.assertIn(b"--blue: #244bce", stylesheet.data)
        self.assertIn(b"--starlight: #f4c66a", stylesheet.data)
        self.assertIn(b"--nebula-pink: #e879c5", stylesheet.data)
        self.assertIn(b"--moon-silver: #dce5f5", stylesheet.data)
        self.assertEqual(shell_script.status_code, 200)
        self.assertIn(b"sidebar-collapsed", shell_script.data)
        stylesheet.close()
        shell_script.close()

    def test_authenticated_shell_has_working_page_navigation_and_menus(self):
        response = self.login("owner")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"aria-label=\"Main navigation\"", response.data)
        self.assertIn(b"Factory Learning Lab", response.data)
        self.assertIn(b"aria-label=\"Breadcrumb\"", response.data)
        self.assertIn(b"notifications-menu", response.data)
        self.assertIn(b"profile-menu", response.data)
        self.assertIn(b"Collapse sidebar", response.data)
        self.assertIn(b"Switch to dark mode", response.data)

    def test_dashboard_shows_sample_preview_and_interactive_quest(self):
        response = self.login("owner")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Business overview", response.data)
        self.assertIn(b"LIVE DATABASE SNAPSHOT", response.data)
        self.assertIn(b"\xe2\x82\xb90.00", response.data)
        self.assertIn(b"DEMO PREVIEW", response.data)
        self.assertIn(b"188", response.data)
        self.assertIn(b"32", response.data)
        self.assertIn(b"The Factory Quest", response.data)
        self.assertIn(b"missionYield", response.data)
        self.assertIn(b"dashboard.js", response.data)
        self.assertIn(b"not yet connected to live transactions", response.data)
        self.assertIn(b"30 MINI CHALLENGES", response.data)
        self.assertIn(b"factory-lab.js", response.data)
        self.assertIn(b"role-dashboard.js", response.data)

    def test_dashboard_is_personalized_for_all_five_roles(self):
        role_views = (
            ("sales_a", b"Sales workspace", b"My latest orders"),
            ("factory_admin", b"Factory operations", b"Dispatch queue"),
            (
                "production_supervisor",
                b"Production control",
                b"Latest production runs",
            ),
            ("accountant", b"Audit and finance", b"READ-ONLY SNAPSHOT"),
            ("owner", b"Business overview", b"Recent audit activity"),
        )

        for username, expected_heading, expected_detail in role_views:
            response = self.login(username)

            self.assertEqual(response.status_code, 200)
            self.assertIn(expected_heading, response.data)
            self.assertIn(expected_detail, response.data)
            self.assertIn(b"ROLE WORKSPACE", response.data)
            self.client.post("/auth/logout")

    def test_role_dashboards_have_working_contextual_actions_and_shortcuts(self):
        role_actions = (
            ("sales_a", b"Plan your next customer promise", b"View my latest orders"),
            ("factory_admin", b"Keep orders, stock, and evidence aligned", b"View dispatch queue"),
            ("production_supervisor", b"Plan production against real stock", b"Review material balances"),
            ("accountant", b"Review business signals without changing records", b"Review recent audit events"),
            ("owner", b"See what needs attention across the business", b"View business trends"),
        )

        for username, expected_action, expected_secondary in role_actions:
            response = self.login(username)

            self.assertEqual(response.status_code, 200)
            self.assertIn(expected_action, response.data)
            self.assertIn(expected_secondary, response.data)
            primary_path = (
                b'href="/finance/intelligence"'
                if username in {"factory_admin", "accountant", "owner"}
                else
                b'href="/production/intelligence"'
                if username == "production_supervisor"
                else b'href="/orders/intelligence"'
            )
            self.assertIn(primary_path, response.data)

            shortcut_ids = re.findall(rb'href="/dashboard#([^"]+)"', response.data)
            for shortcut_id in shortcut_ids:
                self.assertIn(
                    b'id="' + shortcut_id + b'"',
                    response.data,
                    f"{username} has a shortcut to missing section {shortcut_id!r}",
                )
            self.client.post("/auth/logout")

    def test_dashboard_financial_totals_use_saved_invoice_and_payment_records(self):
        with self.app.app_context():
            db = get_db()
            users = {
                row["username"]: row["id"]
                for row in db.execute("SELECT id, username FROM users").fetchall()
            }
            customer_id = db.execute(
                """
                INSERT INTO customers (name, state, created_by, created_at)
                VALUES ('Benchmark Retailer', 'Tamil Nadu', ?, '2026-11-27T00:00:00+00:00')
                """,
                (users["sales_a"],),
            ).lastrowid
            order_id = db.execute(
                """
                INSERT INTO orders
                    (order_number, customer_id, salesman_id, status, created_at, updated_at)
                VALUES (
                    'TEST-ORDER-001', ?, ?, 'dispatched',
                    '2026-11-27T00:00:00+00:00', '2026-11-27T00:00:00+00:00'
                )
                """,
                (customer_id, users["sales_a"]),
            ).lastrowid
            db.execute(
                """
                INSERT INTO invoices (
                    invoice_number, order_id, taxable_amount_paise, cgst_paise,
                    sgst_paise, igst_paise, total_paise, issued_by, issued_at
                )
                VALUES ('TEST-INV-001', ?, 750000, 18750, 18750, 0, 787500, ?, '2026-11-27T00:00:00+00:00')
                """,
                (order_id, users["factory_admin"]),
            )
            db.execute(
                """
                INSERT INTO payments (order_id, amount_paise, received_by, received_at)
                VALUES (?, 400000, ?, '2026-11-27T00:00:00+00:00')
                """,
                (order_id, users["factory_admin"]),
            )
            db.commit()

        response = self.login("owner")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"1", response.data)
        self.assertIn(b"\xe2\x82\xb97,875.00", response.data)
        self.assertIn(b"\xe2\x82\xb93,875.00", response.data)
        chart_data = re.search(
            rb'<script id="roleDashboardChartData" type="application/json">(.*?)</script>',
            response.data,
            re.DOTALL,
        )
        self.assertIsNotNone(chart_data)
        charts = json.loads(chart_data.group(1))
        sales_chart = next(
            chart for chart in charts if chart["id"] == "salesTrendChart"
        )
        self.assertEqual(sales_chart["labels"], ["2026-11"])
        self.assertEqual(sales_chart["values"], [787500])

    def test_factory_lab_has_thirty_unique_sample_challenges(self):
        challenge_ids = [challenge["id"] for challenge in FACTORY_CHALLENGES]

        self.assertEqual(len(FACTORY_CHALLENGES), 30)
        self.assertEqual(len(challenge_ids), len(set(challenge_ids)))
        self.assertEqual(
            {challenge["category"] for challenge in FACTORY_CHALLENGES},
            {
                "Production",
                "Inventory",
                "Sales & pricing",
                "GST & payments",
                "Cost & BOM",
                "Quality",
            },
        )

    def test_profile_is_a_separate_protected_page(self):
        response = self.client.get("/profile")
        self.assertEqual(response.status_code, 302)

        self.login("sales_a")
        response = self.client.get("/profile")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"My profile", response.data)
        self.assertIn(b"sales_a", response.data)
        self.assertIn(b"Change password", response.data)
        self.assertIn(b"/profile/details", response.data)

    def test_profile_name_change_is_saved_and_audited(self):
        self.login("sales_a")
        response = self.client.post(
            "/profile/details",
            data={"display_name": "Sales Lead"},
            follow_redirects=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Sales Lead", response.data)
        with self.app.app_context():
            saved_name = get_db().execute(
                "SELECT display_name FROM users WHERE username = 'sales_a'"
            ).fetchone()["display_name"]
            audit_action = get_db().execute(
                "SELECT action FROM audit_events WHERE action = 'user.profile_updated'"
            ).fetchone()["action"]
        self.assertEqual(saved_name, "Sales Lead")
        self.assertEqual(audit_action, "user.profile_updated")

    def test_password_change_checks_current_password_and_audits(self):
        self.login("sales_a")
        response = self.client.post(
            "/profile/password",
            data={
                "current_password": "not-the-current-password",
                "new_password": "NewSecurePassword123!",
                "confirm_password": "NewSecurePassword123!",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Your current password was not correct.", response.data)

        response = self.client.post(
            "/profile/password",
            data={
                "current_password": "TestPassword123!",
                "new_password": "NewSecurePassword123!",
                "confirm_password": "NewSecurePassword123!",
            },
            follow_redirects=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Your password was changed successfully.", response.data)

        with self.app.app_context():
            self.assertTrue(
                check_password_hash(
                    get_password_hash("sales_a"), "NewSecurePassword123!"
                )
            )
            audit = get_db().execute(
                "SELECT action FROM audit_events WHERE action = 'user.password_changed'"
            ).fetchone()
        self.assertIsNotNone(audit)

    def test_invalid_login_does_not_open_workspace(self):
        response = self.login("sales_a", "wrong-password")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"The username or password was not correct.", response.data)
        self.assertNotIn(b"YOUR WORKSPACE IS READY", response.data)

    def test_role_guard_rejects_other_roles_and_allows_owner(self):
        self.login("sales_a")
        self.assertEqual(self.client.get("/test/owner-only").status_code, 403)

        self.client.post("/auth/logout")
        self.login("owner")
        response = self.client.get("/test/owner-only")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"owner-only content")

    def test_logout_ends_protected_session(self):
        self.login("owner")
        response = self.client.post("/auth/logout", follow_redirects=False)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/dashboard").status_code, 302)

    def test_authentication_events_are_audited(self):
        self.login("sales_a")
        self.client.post("/auth/logout")

        with self.app.app_context():
            actions = [
                row["action"]
                for row in get_db()
                .execute(
                    """
                    SELECT action FROM audit_events
                    WHERE action IN ('auth.login_succeeded', 'auth.logout')
                    ORDER BY id
                    """
                )
                .fetchall()
            ]

        self.assertEqual(actions, ["auth.login_succeeded", "auth.logout"])

    def test_login_form_rejects_missing_csrf_token(self):
        csrf_dir = tempfile.TemporaryDirectory()
        try:
            csrf_app = create_app(
                {
                    "TESTING": True,
                    "WTF_CSRF_ENABLED": True,
                    "SECRET_KEY": "csrf-test-key",
                    "DATABASE": os.path.join(csrf_dir.name, "csrf.sqlite3"),
                    "DEMO_PASSWORD": "TestPassword123!",
                }
            )
            response = csrf_app.test_client().post(
                "/auth/login",
                data={"username": "sales_a", "password": "TestPassword123!"},
            )
            self.assertEqual(response.status_code, 400)
        finally:
            csrf_dir.cleanup()

    def test_stock_ledger_rejects_negative_balance(self):
        with self.app.app_context():
            db = get_db()
            cursor = db.execute(
                """
                INSERT INTO raw_materials (sku, name, unit, created_at)
                VALUES ('TEST-FLOUR', 'Test flour', 'kg', 'test')
                """
            )
            material_id = cursor.lastrowid
            db.execute(
                """
                INSERT INTO material_stock_ledger
                    (raw_material_id, quantity_milliunits, source_type, created_at)
                VALUES (?, 1000, 'opening', 'test')
                """,
                (material_id,),
            )

            with self.assertRaisesRegex(
                sqlite3.IntegrityError, "Insufficient raw material stock"
            ):
                db.execute(
                    """
                    INSERT INTO material_stock_ledger
                        (raw_material_id, quantity_milliunits, source_type, created_at)
                    VALUES (?, -1001, 'production', 'test')
                    """,
                    (material_id,),
                )

            balance = db.execute(
                """
                SELECT SUM(quantity_milliunits)
                FROM material_stock_ledger
                WHERE raw_material_id = ?
                """,
                (material_id,),
            ).fetchone()[0]

        self.assertEqual(balance, 1000)


if __name__ == "__main__":
    unittest.main()

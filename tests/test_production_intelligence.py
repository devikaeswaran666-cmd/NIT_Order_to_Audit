import os
import tempfile
import unittest
import uuid

from app import create_app
from app.bom import current_bom_items
from app.db import get_db
from app.production_intelligence import (
    compare_production_plans,
    create_bom_version,
    get_production_workspace,
    record_production_run,
    record_waste_reason,
    review_bom_version,
    simulate_bom,
)


class ProductionIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.app = create_app(
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "production-intelligence-test-key",
                "DATABASE": os.path.join(self.temp_dir.name, "production.sqlite3"),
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
            self.flour_id = db.execute(
                """
                INSERT INTO raw_materials
                    (sku, name, unit, purchase_price_paise, created_at)
                VALUES ('FLOUR', 'Flour', 'kg', 4500, '2026-01-01')
                """
            ).lastrowid
            self.oil_id = db.execute(
                """
                INSERT INTO raw_materials
                    (sku, name, unit, purchase_price_paise, created_at)
                VALUES ('OIL', 'Oil', 'litre', 6000, '2026-01-01')
                """
            ).lastrowid
            supervisor_id = self.users["production_supervisor"]
            db.executemany(
                """
                INSERT INTO bom_items
                    (product_id, raw_material_id, planned_quantity_milliunits,
                     expected_good_packets, created_by, created_at)
                VALUES (?, ?, ?, 200, ?, '2026-01-01')
                """,
                [
                    (self.product_id, self.flour_id, 40000, supervisor_id),
                    (self.product_id, self.oil_id, 10000, supervisor_id),
                ],
            )
            db.executemany(
                """
                INSERT INTO material_stock_ledger
                    (raw_material_id, quantity_milliunits, source_type,
                     notes, created_at)
                VALUES (?, ?, 'opening', 'Opening stock', '2026-01-01')
                """,
                [(self.flour_id, 100000), (self.oil_id, 30000)],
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

    def test_bom_simulator_scales_materials_and_labels_zero_history_costs(self):
        with self.app.app_context():
            result = simulate_bom(self.product_id, 100)

        materials = {item["name"]: item for item in result["materials"]}
        self.assertEqual(materials["Flour"]["required_milliunits"], 20000)
        self.assertEqual(materials["Oil"]["required_milliunits"], 5000)
        self.assertEqual(result["estimated_material_cost_paise"], 120000)
        self.assertEqual(result["estimated_labour_cost_paise"], 0)
        self.assertEqual(result["estimated_utilities_cost_paise"], 0)
        self.assertEqual(result["estimated_cost_per_packet_paise"], 1200)
        self.assertTrue(result["all_materials_available"])
        self.assertTrue(result["simulation_only"])

    def test_decision_lab_compares_multiple_real_bom_scenarios(self):
        with self.app.app_context():
            result = compare_production_plans(
                self.product_id,
                [
                    {"name": "Small", "packets": 100},
                    {"name": "Standard", "packets": 200},
                ],
            )

        self.assertEqual(len(result["scenarios"]), 2)
        self.assertEqual(result["scenarios"][0]["material_cost_paise"], 120000)
        self.assertEqual(result["scenarios"][1]["material_cost_paise"], 240000)
        self.assertEqual(result["historical_batches"], 0)
        self.assertIn("No history", result["forecast_basis"])

    def test_production_run_updates_consumption_output_and_fingerprint(self):
        with self.app.app_context():
            result = record_production_run(
                {
                    "client_run_id": str(uuid.uuid4()),
                    "product_id": self.product_id,
                    "expected_good_packets": 200,
                    "actual_good_packets": 188,
                    "damaged_packets": 6,
                    "labour_cost": "1200.00",
                    "utilities_cost": "600.00",
                    "materials": [
                        {"material_id": self.flour_id, "quantity": "40"},
                        {"material_id": self.oil_id, "quantity": "10.5"},
                    ],
                },
                self.users["production_supervisor"],
            )
            db = get_db()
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
            audit = db.execute(
                "SELECT action FROM audit_events WHERE action = 'production.run_recorded'"
            ).fetchone()
            workspace = get_production_workspace(result["id"])

        self.assertEqual(stock, {"Flour": 60000, "Oil": 19500})
        self.assertEqual(finished, 188)
        self.assertIsNotNone(audit)
        fingerprint = workspace["selected_run"]
        self.assertEqual(fingerprint["yield_percent"], 94)
        self.assertEqual(len(fingerprint["fingerprint"]), 16)
        oil = next(item for item in fingerprint["materials"] if item["name"] == "Oil")
        self.assertEqual(oil["variance_percent"], 5)
        self.assertEqual(fingerprint["damaged_packets"], 6)

    def test_stock_shortage_rolls_back_whole_production_batch(self):
        with self.app.app_context():
            with self.assertRaisesRegex(
                ValueError, "non-expired lots and untracked stock are insufficient"
            ):
                record_production_run(
                    {
                        "client_run_id": str(uuid.uuid4()),
                        "product_id": self.product_id,
                        "expected_good_packets": 200,
                        "actual_good_packets": 100,
                        "materials": [
                            {"material_id": self.flour_id, "quantity": "101"},
                            {"material_id": self.oil_id, "quantity": "5"},
                        ],
                    },
                    self.users["production_supervisor"],
                )
            db = get_db()
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM production_runs").fetchone()[0], 0
            )
            self.assertEqual(
                db.execute(
                    "SELECT SUM(quantity_milliunits) FROM material_stock_ledger WHERE raw_material_id = ?",
                    (self.flour_id,),
                ).fetchone()[0],
                100000,
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM audit_events WHERE action = 'production.run_recorded'").fetchone()[0],
                0,
            )

    def test_waste_reason_analytics_group_real_entries_by_reason_and_unit(self):
        with self.app.app_context():
            run = record_production_run(
                {
                    "client_run_id": str(uuid.uuid4()),
                    "product_id": self.product_id,
                    "expected_good_packets": 200,
                    "actual_good_packets": 188,
                    "materials": [
                        {"material_id": self.flour_id, "quantity": "40"},
                        {"material_id": self.oil_id, "quantity": "10"},
                    ],
                },
                self.users["production_supervisor"],
            )
            with self.assertRaisesRegex(ValueError, "Select the related material"):
                record_waste_reason(
                    {
                        "production_run_id": run["id"],
                        "reason_code": "process_spill",
                        "quantity": "1.5",
                    },
                    self.users["production_supervisor"],
                )
            record_waste_reason(
                {
                    "production_run_id": run["id"],
                    "raw_material_id": self.flour_id,
                    "reason_code": "process_spill",
                    "quantity": "1.25",
                    "notes": "Spill at mixer transfer",
                },
                self.users["production_supervisor"],
            )
            record_waste_reason(
                {
                    "production_run_id": run["id"],
                    "reason_code": "process_spill",
                    "quantity": "0",
                    "notes": "Small, non-material-specific loss",
                },
                self.users["production_supervisor"],
            )
            waste = get_production_workspace()["waste_intelligence"]

        self.assertEqual(len(waste), 2)
        flour_group = next(item for item in waste if item["unit"] == "kg")
        self.assertEqual(flour_group["entry_count"], 1)
        self.assertEqual(flour_group["quantity_milliunits"], 1250)
        self.assertEqual(flour_group["reason"], "Process spill")

    def test_bom_version_requires_independent_review_and_changes_active_recipe(self):
        with self.app.app_context():
            version_id = create_bom_version(
                {
                    "product_id": self.product_id,
                    "expected_good_packets": 200,
                    "notes": "Increase flour for texture trial",
                    "materials": [
                        {"material_id": self.flour_id, "quantity": "50"},
                        {"material_id": self.oil_id, "quantity": "10"},
                    ],
                },
                self.users["production_supervisor"],
            )
            with self.assertRaisesRegex(ValueError, "different authorized user"):
                review_bom_version(
                    version_id,
                    self.users["production_supervisor"],
                    "approve",
                )
            reviewer = self.users["factory_admin"]
            self.assertEqual(
                review_bom_version(version_id, reviewer, "approve", "Approved"),
                "approved",
            )
            items = current_bom_items(get_db(), self.product_id)
            simulation = simulate_bom(self.product_id, 100)
            workspace = get_production_workspace()

        flour = next(item for item in items if item["name"] == "Flour")
        self.assertEqual(flour["planned_quantity_milliunits"], 50000)
        self.assertEqual(flour["bom_version_number"], 1)
        self.assertEqual(
            next(item for item in simulation["materials"] if item["name"] == "Flour")[
                "required_milliunits"
            ],
            25000,
        )
        self.assertEqual(workspace["bom_versions"][0]["status"], "approved")
        self.assertEqual(workspace["bom_versions"][0]["reviewer"], "Factory Admin")

    def test_authenticated_page_and_roles(self):
        self.login("accountant")
        response = self.client.get("/production/intelligence")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"BOM what-if simulator", response.data)
        self.assertIn(b"Consumption fingerprint", response.data)
        self.assertIn(b"Yield learning engine", response.data)
        self.assertIn(b"Production decision laboratory", response.data)
        self.assertNotIn(b"Record actual production", response.data)
        self.assertNotIn(b"Submit draft for independent review", response.data)

        denied = self.client.post("/production/api/runs", json={})
        self.assertEqual(denied.status_code, 403)
        denied_bom = self.client.post("/production/api/bom-versions", json={})
        self.assertEqual(denied_bom.status_code, 403)

        self.client.post("/auth/logout")
        self.login("sales_a")
        self.assertEqual(self.client.get("/production/intelligence").status_code, 403)

    def test_routes_simulate_and_reject_invalid_run_and_self_approval(self):
        self.login("production_supervisor")
        simulation = self.client.post(
            "/production/api/bom-simulation",
            json={"product_id": self.product_id, "target_packets": 100},
        )
        self.assertEqual(simulation.status_code, 200)
        run = self.client.post(
            "/production/api/runs",
            json={
                "client_run_id": str(uuid.uuid4()),
                "product_id": self.product_id,
                "expected_good_packets": 200,
                "actual_good_packets": 188,
                "materials": [
                    {"material_id": self.flour_id, "quantity": "40"},
                    {"material_id": self.oil_id, "quantity": "10"},
                ],
            },
        )
        self.assertEqual(run.status_code, 201)
        bad = self.client.post(
            "/production/api/runs",
            json={
                "client_run_id": str(uuid.uuid4()),
                "product_id": self.product_id,
                "expected_good_packets": 200,
                "actual_good_packets": 188,
                "materials": [
                    {"material_id": self.flour_id, "quantity": "40.0001"},
                    {"material_id": self.oil_id, "quantity": "10"},
                ],
            },
        )
        self.assertEqual(bad.status_code, 400)

    def test_run_submission_key_prevents_repeated_stock_posting(self):
        self.login("production_supervisor")
        payload = {
            "client_run_id": str(uuid.uuid4()),
            "product_id": self.product_id,
            "expected_good_packets": 200,
            "actual_good_packets": 188,
            "materials": [
                {"material_id": self.flour_id, "quantity": "40"},
                {"material_id": self.oil_id, "quantity": "10"},
            ],
        }
        first = self.client.post("/production/api/runs", json=payload)
        retry = self.client.post("/production/api/runs", json=payload)

        self.assertEqual(first.status_code, 201)
        self.assertEqual(retry.status_code, 200)
        self.assertFalse(first.get_json()["duplicate"])
        self.assertTrue(retry.get_json()["duplicate"])
        self.assertEqual(first.get_json()["id"], retry.get_json()["id"])
        with self.app.app_context():
            db = get_db()
            self.assertEqual(db.execute("SELECT COUNT(*) FROM production_runs").fetchone()[0], 1)
            self.assertEqual(
                db.execute(
                    "SELECT SUM(quantity_milliunits) FROM material_stock_ledger WHERE raw_material_id = ?",
                    (self.flour_id,),
                ).fetchone()[0],
                60000,
            )

    def test_working_migration_adds_bom_version_to_existing_runs_table(self):
        with self.app.app_context():
            db = get_db()
            db.execute("DROP TABLE production_consumption")
            db.execute("DROP TABLE production_runs")
            db.execute(
                """
                CREATE TABLE production_runs (
                    id INTEGER PRIMARY KEY,
                    run_number TEXT NOT NULL UNIQUE,
                    product_id INTEGER NOT NULL REFERENCES products(id),
                    expected_good_packets INTEGER NOT NULL,
                    actual_good_packets INTEGER NOT NULL,
                    damaged_packets INTEGER NOT NULL DEFAULT 0,
                    labour_cost_paise INTEGER NOT NULL DEFAULT 0,
                    utilities_cost_paise INTEGER NOT NULL DEFAULT 0,
                    supervisor_id INTEGER NOT NULL REFERENCES users(id),
                    produced_at TEXT NOT NULL
                )
                """
            )
            db.commit()
        from app.db import init_db

        with self.app.app_context():
            init_db()
            columns = {
                row["name"] for row in get_db().execute("PRAGMA table_info(production_runs)")
            }
        self.assertIn("bom_version_id", columns)


if __name__ == "__main__":
    unittest.main()

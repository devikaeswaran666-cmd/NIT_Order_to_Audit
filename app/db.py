import json
import sqlite3
from datetime import datetime, timezone

from flask import current_app, g
from werkzeug.security import generate_password_hash

ROLES = (
    "salesman",
    "factory_admin",
    "production_supervisor",
    "accountant_auditor",
    "owner",
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK (
        role IN (
            'salesman',
            'factory_admin',
            'production_supervisor',
            'accountant_auditor',
            'owner'
        )
    ),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS customers (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    gstin TEXT,
    state TEXT NOT NULL,
    city TEXT,
    address TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    pack_size TEXT NOT NULL,
    selling_price_paise INTEGER NOT NULL CHECK (selling_price_paise >= 0),
    gst_rate_basis_points INTEGER NOT NULL CHECK (gst_rate_basis_points >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS raw_materials (
    id INTEGER PRIMARY KEY,
    sku TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    unit TEXT NOT NULL,
    purchase_price_paise INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_price_paise >= 0),
    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bom_items (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    planned_quantity_milliunits INTEGER NOT NULL
        CHECK (planned_quantity_milliunits > 0),
    expected_good_packets INTEGER NOT NULL CHECK (expected_good_packets > 0),
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (product_id, raw_material_id)
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY,
    order_number TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    salesman_id INTEGER NOT NULL REFERENCES users(id),
    status TEXT NOT NULL DEFAULT 'pending_verification'
        CHECK (status IN (
            'pending_verification', 'verified', 'approved',
            'invoiced', 'partially_dispatched', 'dispatched', 'cancelled'
        )),
    verified_by INTEGER REFERENCES users(id),
    approved_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_plans (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    planned_packets INTEGER NOT NULL CHECK (planned_packets > 0),
    planned_for TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'cancelled')),
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_production_plans_product_date
    ON production_plans(product_id, planned_for, status);

CREATE TABLE IF NOT EXISTS production_run_submissions (
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_run_id TEXT NOT NULL,
    production_run_id INTEGER NOT NULL UNIQUE REFERENCES production_runs(id),
    submitted_at TEXT NOT NULL,
    PRIMARY KEY (user_id, client_run_id)
);

CREATE TABLE IF NOT EXISTS order_items (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity_packets INTEGER NOT NULL CHECK (quantity_packets > 0),
    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise >= 0),
    gst_rate_basis_points INTEGER NOT NULL CHECK (gst_rate_basis_points >= 0)
);

CREATE TABLE IF NOT EXISTS invoices (
    id INTEGER PRIMARY KEY,
    invoice_number TEXT NOT NULL UNIQUE,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
    taxable_amount_paise INTEGER NOT NULL CHECK (taxable_amount_paise >= 0),
    cgst_paise INTEGER NOT NULL DEFAULT 0 CHECK (cgst_paise >= 0),
    sgst_paise INTEGER NOT NULL DEFAULT 0 CHECK (sgst_paise >= 0),
    igst_paise INTEGER NOT NULL DEFAULT 0 CHECK (igst_paise >= 0),
    total_paise INTEGER NOT NULL CHECK (total_paise >= 0),
    issued_by INTEGER NOT NULL REFERENCES users(id),
    issued_at TEXT NOT NULL,
    CHECK (
        (igst_paise = 0 AND (cgst_paise > 0 OR sgst_paise > 0))
        OR (cgst_paise = 0 AND sgst_paise = 0)
    )
);

CREATE TABLE IF NOT EXISTS offline_order_submissions (
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_order_id TEXT NOT NULL,
    order_id INTEGER NOT NULL UNIQUE REFERENCES orders(id),
    requested_by TEXT NOT NULL,
    synced_at TEXT NOT NULL,
    PRIMARY KEY (user_id, client_order_id)
);

CREATE TABLE IF NOT EXISTS dispatches (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    quantity_packets INTEGER NOT NULL CHECK (quantity_packets > 0),
    dispatched_by INTEGER NOT NULL REFERENCES users(id),
    dispatched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_purchases (
    id INTEGER PRIMARY KEY,
    purchase_number TEXT NOT NULL UNIQUE,
    supplier_name TEXT NOT NULL,
    purchased_by INTEGER NOT NULL REFERENCES users(id),
    purchased_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_purchase_items (
    id INTEGER PRIMARY KEY,
    purchase_id INTEGER NOT NULL REFERENCES material_purchases(id),
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    quantity_milliunits INTEGER NOT NULL CHECK (quantity_milliunits > 0),
    unit_price_paise INTEGER NOT NULL CHECK (unit_price_paise >= 0)
);

CREATE TABLE IF NOT EXISTS production_runs (
    id INTEGER PRIMARY KEY,
    run_number TEXT NOT NULL UNIQUE,
    product_id INTEGER NOT NULL REFERENCES products(id),
    bom_version_id INTEGER REFERENCES bom_versions(id),
    expected_good_packets INTEGER NOT NULL CHECK (expected_good_packets > 0),
    actual_good_packets INTEGER NOT NULL CHECK (actual_good_packets >= 0),
    damaged_packets INTEGER NOT NULL DEFAULT 0 CHECK (damaged_packets >= 0),
    labour_cost_paise INTEGER NOT NULL DEFAULT 0 CHECK (labour_cost_paise >= 0),
    utilities_cost_paise INTEGER NOT NULL DEFAULT 0 CHECK (utilities_cost_paise >= 0),
    supervisor_id INTEGER NOT NULL REFERENCES users(id),
    produced_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS production_consumption (
    id INTEGER PRIMARY KEY,
    production_run_id INTEGER NOT NULL REFERENCES production_runs(id),
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    planned_quantity_milliunits INTEGER NOT NULL
        CHECK (planned_quantity_milliunits >= 0),
    actual_quantity_milliunits INTEGER NOT NULL
        CHECK (actual_quantity_milliunits >= 0),
    unit_cost_paise INTEGER NOT NULL CHECK (unit_cost_paise >= 0),
    UNIQUE (production_run_id, raw_material_id)
);

CREATE TABLE IF NOT EXISTS bom_versions (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    version_number INTEGER NOT NULL CHECK (version_number > 0),
    expected_good_packets INTEGER NOT NULL CHECK (expected_good_packets > 0),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'rejected')),
    notes TEXT NOT NULL DEFAULT '',
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    reviewed_by INTEGER REFERENCES users(id),
    reviewed_at TEXT,
    review_note TEXT NOT NULL DEFAULT '',
    UNIQUE (product_id, version_number)
);

CREATE INDEX IF NOT EXISTS idx_bom_versions_product_status
    ON bom_versions(product_id, status, version_number);

CREATE TABLE IF NOT EXISTS bom_version_items (
    id INTEGER PRIMARY KEY,
    bom_version_id INTEGER NOT NULL REFERENCES bom_versions(id),
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    planned_quantity_milliunits INTEGER NOT NULL
        CHECK (planned_quantity_milliunits > 0),
    unit_cost_paise INTEGER NOT NULL CHECK (unit_cost_paise >= 0),
    UNIQUE (bom_version_id, raw_material_id)
);

CREATE TABLE IF NOT EXISTS production_waste_reasons (
    id INTEGER PRIMARY KEY,
    production_run_id INTEGER NOT NULL REFERENCES production_runs(id),
    raw_material_id INTEGER REFERENCES raw_materials(id),
    reason_code TEXT NOT NULL CHECK (
        reason_code IN (
            'process_spill',
            'overfill',
            'quality_reject',
            'setup_loss',
            'packaging_damage',
            'equipment_issue',
            'other'
        )
    ),
    quantity_milliunits INTEGER NOT NULL DEFAULT 0
        CHECK (quantity_milliunits >= 0),
    notes TEXT NOT NULL DEFAULT '',
    recorded_by INTEGER NOT NULL REFERENCES users(id),
    recorded_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_production_waste_run
    ON production_waste_reasons(production_run_id, recorded_at);

CREATE TABLE IF NOT EXISTS material_stock_ledger (
    id INTEGER PRIMARY KEY,
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    quantity_milliunits INTEGER NOT NULL CHECK (quantity_milliunits != 0),
    source_type TEXT NOT NULL CHECK (
        source_type IN ('opening', 'purchase', 'production', 'adjustment')
    ),
    source_id INTEGER,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS finished_goods_stock_ledger (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity_packets INTEGER NOT NULL CHECK (quantity_packets != 0),
    source_type TEXT NOT NULL CHECK (
        source_type IN ('opening', 'production', 'dispatch', 'adjustment')
    ),
    source_id INTEGER,
    notes TEXT,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS material_lots (
    id INTEGER PRIMARY KEY,
    lot_number TEXT NOT NULL UNIQUE,
    raw_material_id INTEGER NOT NULL REFERENCES raw_materials(id),
    purchase_id INTEGER NOT NULL REFERENCES material_purchases(id),
    purchase_item_id INTEGER NOT NULL UNIQUE REFERENCES material_purchase_items(id),
    receipt_ledger_id INTEGER NOT NULL UNIQUE REFERENCES material_stock_ledger(id),
    received_quantity_milliunits INTEGER NOT NULL
        CHECK (received_quantity_milliunits > 0),
    received_at TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_material_lots_expiry
    ON material_lots(raw_material_id, expires_on, received_at);

CREATE TABLE IF NOT EXISTS material_lot_issues (
    id INTEGER PRIMARY KEY,
    lot_id INTEGER NOT NULL REFERENCES material_lots(id),
    production_run_id INTEGER NOT NULL REFERENCES production_runs(id),
    quantity_milliunits INTEGER NOT NULL CHECK (quantity_milliunits > 0),
    issued_at TEXT NOT NULL,
    UNIQUE (lot_id, production_run_id)
);

CREATE INDEX IF NOT EXISTS idx_material_lot_issues_run
    ON material_lot_issues(production_run_id, lot_id);

CREATE TABLE IF NOT EXISTS stock_reconciliations (
    id INTEGER PRIMARY KEY,
    stock_type TEXT NOT NULL CHECK (stock_type IN ('raw_material', 'finished_good')),
    item_id INTEGER NOT NULL,
    ledger_quantity INTEGER NOT NULL CHECK (ledger_quantity >= 0),
    counted_quantity INTEGER NOT NULL CHECK (counted_quantity >= 0),
    difference INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'confirmed', 'adjusted')),
    notes TEXT NOT NULL DEFAULT '',
    counted_by INTEGER NOT NULL REFERENCES users(id),
    counted_at TEXT NOT NULL,
    reviewed_by INTEGER REFERENCES users(id),
    reviewed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_stock_reconciliations_status
    ON stock_reconciliations(status, counted_at DESC);

CREATE TABLE IF NOT EXISTS material_lot_adjustments (
    id INTEGER PRIMARY KEY,
    lot_id INTEGER NOT NULL REFERENCES material_lots(id),
    reconciliation_id INTEGER NOT NULL REFERENCES stock_reconciliations(id),
    quantity_milliunits INTEGER NOT NULL CHECK (quantity_milliunits != 0),
    created_by INTEGER NOT NULL REFERENCES users(id),
    created_at TEXT NOT NULL,
    UNIQUE (lot_id, reconciliation_id)
);

CREATE INDEX IF NOT EXISTS idx_material_lot_adjustments_lot
    ON material_lot_adjustments(lot_id, reconciliation_id);

CREATE TABLE IF NOT EXISTS payments (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES orders(id),
    amount_paise INTEGER NOT NULL CHECK (amount_paise > 0),
    reference TEXT,
    received_by INTEGER NOT NULL REFERENCES users(id),
    received_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT,
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);
CREATE INDEX IF NOT EXISTS idx_orders_status ON orders(status);
CREATE INDEX IF NOT EXISTS idx_material_ledger_item
    ON material_stock_ledger(raw_material_id, id);
CREATE INDEX IF NOT EXISTS idx_finished_ledger_product
    ON finished_goods_stock_ledger(product_id, id);
CREATE INDEX IF NOT EXISTS idx_audit_events_created ON audit_events(created_at);

CREATE TRIGGER IF NOT EXISTS prevent_negative_material_stock
BEFORE INSERT ON material_stock_ledger
WHEN NEW.quantity_milliunits < 0
 AND (
    SELECT COALESCE(SUM(quantity_milliunits), 0)
    FROM material_stock_ledger
    WHERE raw_material_id = NEW.raw_material_id
 ) + NEW.quantity_milliunits < 0
BEGIN
    SELECT RAISE(ABORT, 'Insufficient raw material stock');
END;

CREATE TRIGGER IF NOT EXISTS prevent_negative_finished_goods_stock
BEFORE INSERT ON finished_goods_stock_ledger
WHEN NEW.quantity_packets < 0
 AND (
    SELECT COALESCE(SUM(quantity_packets), 0)
    FROM finished_goods_stock_ledger
    WHERE product_id = NEW.product_id
 ) + NEW.quantity_packets < 0
BEGIN
    SELECT RAISE(ABORT, 'Insufficient finished goods stock');
END;

CREATE TRIGGER IF NOT EXISTS immutable_material_stock_ledger_update
BEFORE UPDATE ON material_stock_ledger
BEGIN
    SELECT RAISE(ABORT, 'Stock ledger entries cannot be changed');
END;

CREATE TRIGGER IF NOT EXISTS immutable_material_stock_ledger_delete
BEFORE DELETE ON material_stock_ledger
BEGIN
    SELECT RAISE(ABORT, 'Stock ledger entries cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS immutable_finished_goods_ledger_update
BEFORE UPDATE ON finished_goods_stock_ledger
BEGIN
    SELECT RAISE(ABORT, 'Stock ledger entries cannot be changed');
END;

CREATE TRIGGER IF NOT EXISTS immutable_finished_goods_ledger_delete
BEFORE DELETE ON finished_goods_stock_ledger
BEGIN
    SELECT RAISE(ABORT, 'Stock ledger entries cannot be deleted');
END;

CREATE TRIGGER IF NOT EXISTS immutable_audit_events_update
BEFORE UPDATE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'Audit events cannot be changed');
END;

CREATE TRIGGER IF NOT EXISTS immutable_audit_events_delete
BEFORE DELETE ON audit_events
BEGIN
    SELECT RAISE(ABORT, 'Audit events cannot be deleted');
END;
"""

DEMO_USERS = (
    ("sales_a", "Salesman A", "salesman"),
    ("factory_admin", "Factory Admin", "factory_admin"),
    ("production_supervisor", "Production Supervisor", "production_supervisor"),
    ("accountant", "Accountant / Auditor", "accountant_auditor"),
    ("owner", "Owner", "owner"),
)


class User:
    def __init__(self, row):
        self.id = row["id"]
        self.username = row["username"]
        self.display_name = row["display_name"]
        self.role = row["role"]
        self.active = bool(row["active"])

    def get_id(self):
        return str(self.id)

    @property
    def is_active(self):
        return self.active

    @property
    def is_authenticated(self):
        return True

    @property
    def is_anonymous(self):
        return False


def get_db():
    if "db" not in g:
        connection = sqlite3.connect(current_app.config["DATABASE"])
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        g.db = connection
    return g.db


def close_db(_error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_app(app):
    app.teardown_appcontext(close_db)


def init_db():
    db = get_db()
    db.executescript(SCHEMA)
    production_run_columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(production_runs)").fetchall()
    }
    if "bom_version_id" not in production_run_columns:
        db.execute(
            "ALTER TABLE production_runs "
            "ADD COLUMN bom_version_id INTEGER REFERENCES bom_versions(id)"
        )
    offline_columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(offline_order_submissions)"
        ).fetchall()
    }
    if "requested_by" not in offline_columns:
        db.execute(
            "ALTER TABLE offline_order_submissions "
            "ADD COLUMN requested_by TEXT NOT NULL DEFAULT ''"
        )
    seed_demo_users(db)
    db.commit()


def seed_demo_users(db):
    now = datetime.now(timezone.utc).isoformat()
    password_hash = generate_password_hash(current_app.config["DEMO_PASSWORD"])

    for username, display_name, role in DEMO_USERS:
        existing = db.execute(
            "SELECT id FROM users WHERE username = ?", (username,)
        ).fetchone()
        if existing is not None:
            continue

        cursor = db.execute(
            """
            INSERT INTO users
                (username, display_name, password_hash, role, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (username, display_name, password_hash, role, now, now),
        )
        record_audit_event(
            db,
            cursor.lastrowid,
            "user.seeded",
            "user",
            cursor.lastrowid,
            {"username": username, "role": role},
        )


def get_user_by_username(username):
    row = get_db().execute(
        "SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username,)
    ).fetchone()
    return User(row) if row is not None else None


def get_user_by_id(user_id):
    try:
        parsed_id = int(user_id)
    except (TypeError, ValueError):
        return None

    row = get_db().execute(
        "SELECT * FROM users WHERE id = ? AND active = 1", (parsed_id,)
    ).fetchone()
    return User(row) if row is not None else None


def get_password_hash(username):
    row = get_db().execute(
        "SELECT password_hash FROM users WHERE username = ? COLLATE NOCASE",
        (username,),
    ).fetchone()
    return row["password_hash"] if row is not None else None


def record_audit_event(
    db, user_id, action, entity_type, entity_id=None, details=None
):
    db.execute(
        """
        INSERT INTO audit_events
            (user_id, action, entity_type, entity_id, details_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            user_id,
            action,
            entity_type,
            str(entity_id) if entity_id is not None else None,
            json.dumps(details or {}, sort_keys=True),
            datetime.now(timezone.utc).isoformat(),
        ),
    )

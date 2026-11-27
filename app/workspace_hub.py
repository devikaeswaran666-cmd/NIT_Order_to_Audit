from decimal import Decimal

from flask import Blueprint, render_template
from flask_login import current_user

from app.auth import ROLE_LABELS, role_required
from app.db import get_db

workspace_bp = Blueprint("workspace", __name__, url_prefix="/workspace")

ALL_ROLES = (
    "salesman",
    "factory_admin",
    "production_supervisor",
    "accountant_auditor",
    "owner",
)
OPS_ROLES = ("factory_admin", "production_supervisor", "accountant_auditor", "owner")
FINANCE_ROLES = ("factory_admin", "accountant_auditor", "owner")
SALES_ROLES = ("salesman", "factory_admin", "accountant_auditor", "owner")
PRODUCTION_ROLES = ("factory_admin", "production_supervisor", "accountant_auditor", "owner")


def _menu(key, label, slug, icon, section, description, roles, source, action):
    endpoint = "dashboard" if key == "factory_overview" else (
        "orders.intelligence" if key == "order_intelligence" else f"workspace.{key}"
    )
    href = "/dashboard" if key == "factory_overview" else (
        "/orders/intelligence" if key == "order_intelligence" else f"/workspace/{slug}"
    )
    return {
        "key": key,
        "label": label,
        "slug": slug,
        "icon": icon,
        "section": section,
        "description": description,
        "roles": roles,
        "source": source,
        "action": action,
        "endpoint": endpoint,
        "href": href,
    }


WORKSPACE_MENUS = (
    _menu("factory_overview", "Factory Overview", "factory-overview", "bi-grid-1x2-fill", "COMMAND", "Live role-based summary of saved factory activity, stock, orders, production and finance.", ALL_ROLES, "overview", "Review live factory metrics"),
    _menu("mission_control", "Mission Control", "mission-control", "bi-broadcast-pin", "COMMAND", "Operational queue combining orders awaiting review, production plans and recent audit events.", OPS_ROLES, "mission", "Open relevant operational workspace"),
    _menu("factory_performance", "Factory Performance", "factory-performance", "bi-speedometer2", "COMMAND", "Compare saved production output, order fulfilment and ledger-backed inventory signals.", OPS_ROLES, "performance", "Inspect performance records"),
    _menu("digital_factory_twin", "Digital Factory Twin", "digital-factory-twin", "bi-diagram-3", "COMMAND", "A live read-only model assembled from product recipes, material balances, production and finished stock.", OPS_ROLES, "twin", "Inspect the live factory model"),
    _menu("sales_management", "Sales Management", "sales-management", "bi-graph-up-arrow", "ORDERS & CUSTOMERS", "Browse saved customer orders, invoices and invoice totals. Salesmen see their own order book.", SALES_ROLES, "sales", "Open order intelligence"),
    _menu("order_management", "Order Management", "order-management", "bi-receipt", "ORDERS & CUSTOMERS", "Review order status, packet quantities, invoice values and dispatch totals.", SALES_ROLES, "orders", "Open order intelligence"),
    _menu("order_intelligence", "Order Intelligence", "order-intelligence", "bi-stars", "ORDERS & CUSTOMERS", "Promise estimates, order impact, stock conflicts and the salesman offline order vault.", ALL_ROLES, "orders", "Open order intelligence"),
    _menu("order_dna_explorer", "Order DNA Explorer", "order-dna-explorer", "bi-upc-scan", "ORDERS & CUSTOMERS", "Explore saved order lines with product, quantity, unit rate, GST rate and customer state.", SALES_ROLES, "order_lines", "Open order intelligence"),
    _menu("customer_intelligence", "Customer Intelligence", "customer-intelligence", "bi-people", "ORDERS & CUSTOMERS", "Review customer records, order history, invoiced value and outstanding balances.", SALES_ROLES, "customers", "Review customer records"),
    _menu("delivery_tracking", "Delivery Tracking", "delivery-tracking", "bi-truck", "ORDERS & CUSTOMERS", "Review saved dispatch events and order quantities. Delivery dates are not stored in the current schema.", SALES_ROLES, "deliveries", "Review dispatch records"),
    _menu("production_dashboard", "Production Dashboard", "production-dashboard", "bi-gear-wide-connected", "PRODUCTION & RECIPES", "Review recorded production runs, planned output, actual good packets, damage and yield.", PRODUCTION_ROLES, "production", "Open production intelligence"),
    _menu("bom_intelligence", "BOM Intelligence", "bom-intelligence", "bi-bezier2", "PRODUCTION & RECIPES", "Inspect legacy recipes and approved or draft versioned BOM material requirements.", PRODUCTION_ROLES, "bom", "Open production intelligence"),
    _menu("production_simulator", "Production Simulator", "production-simulator", "bi-sliders", "PRODUCTION & RECIPES", "Compare saved production plans and actual batches; run quantity simulations in Production Intelligence.", ("factory_admin", "production_supervisor", "owner"), "plans", "Open production simulator"),
    _menu("yield_waste_analysis", "Yield and Waste Analysis", "yield-waste-analysis", "bi-activity", "PRODUCTION & RECIPES", "Analyze actual batch yield, recorded damage and persisted waste-reason entries.", PRODUCTION_ROLES, "yield", "Open yield analysis"),
    _menu("batch_passport", "Batch Passport", "batch-passport", "bi-file-earmark-check", "PRODUCTION & RECIPES", "Trace saved batch output, operator, material consumption and linked material-lot issues.", PRODUCTION_ROLES, "batches", "Open batch traceability"),
    _menu("production_capacity", "Production Capacity", "production-capacity", "bi-calendar2-week", "PRODUCTION & RECIPES", "Compare dated production plans with saved output; plans remain forecasts, not completed production.", ("factory_admin", "production_supervisor", "owner"), "plans", "Review production plans"),
    _menu("raw_material_management", "Raw Material Management", "raw-material-management", "bi-boxes", "INVENTORY & SUPPLIERS", "Review active raw materials, current prices and balances computed from the immutable stock ledger.", PRODUCTION_ROLES, "materials", "Open inventory intelligence"),
    _menu("finished_goods_inventory", "Finished Goods Inventory", "finished-goods-inventory", "bi-box-seam", "INVENTORY & SUPPLIERS", "Review product-level finished stock calculated only from ledger entries.", ALL_ROLES, "finished", "Open inventory intelligence"),
    _menu("stock_ledger", "Stock Ledger", "stock-ledger", "bi-journal-text", "INVENTORY & SUPPLIERS", "Browse append-only raw-material and finished-goods stock movements.", OPS_ROLES, "ledger", "Open stock ledger"),
    _menu("material_journey", "Material Journey", "material-journey", "bi-signpost-split", "INVENTORY & SUPPLIERS", "Trace tracked purchase lots from receipt through FEFO issues into production batches.", PRODUCTION_ROLES, "journey", "Open material traceability"),
    _menu("expiry_management", "Expiry Management", "expiry-management", "bi-hourglass-split", "INVENTORY & SUPPLIERS", "Review dated tracked lots and remaining balances in expiry order.", ("factory_admin", "production_supervisor", "owner"), "expiry", "Open expiry management"),
    _menu("supplier_intelligence", "Supplier Intelligence", "supplier-intelligence", "bi-truck-flatbed", "INVENTORY & SUPPLIERS", "Review supplier names and actual purchase history from saved material receipts.", FINANCE_ROLES, "suppliers", "Review purchase records"),
    _menu("gst_invoice_centre", "GST Invoice Centre", "gst-invoice-centre", "bi-receipt-cutoff", "FINANCE & AUDIT", "Review saved invoices, taxable values, CGST, SGST, IGST and customer/order references.", FINANCE_ROLES, "invoices", "Open finance and audit"),
    _menu("payment_management", "Payment Management", "payment-management", "bi-wallet2", "FINANCE & AUDIT", "Review recorded receipts and their linked orders. This reporting page does not alter payments.", FINANCE_ROLES, "payments", "Open finance and audit"),
    _menu("cost_per_packet", "Cost per Packet", "cost-per-packet", "bi-calculator", "FINANCE & AUDIT", "Review actual saved material, labour and utility costs per good packet; unrecorded overhead is excluded.", PRODUCTION_ROLES, "costs", "Open cost analysis"),
    _menu("profit_intelligence", "Profit Intelligence", "profit-intelligence", "bi-graph-up", "FINANCE & AUDIT", "Compare invoiced revenue and recorded production cost totals; this is not allocated product margin.", FINANCE_ROLES, "profit", "Open finance and audit"),
    _menu("cash_flow_dashboard", "Cash Flow Dashboard", "cash-flow-dashboard", "bi-cash-stack", "FINANCE & AUDIT", "Review persisted customer receipts and material purchase values by month.", FINANCE_ROLES, "cashflow", "Open cash flow"),
    _menu("audit_evidence_centre", "Audit Evidence Centre", "audit-evidence-centre", "bi-shield-check", "FINANCE & AUDIT", "Browse the append-only audit log and evidence-linked transaction references.", FINANCE_ROLES, "audit", "Open audit evidence"),
    _menu("reconciliation_centre", "Reconciliation Centre", "reconciliation-centre", "bi-clipboard2-check", "FINANCE & AUDIT", "Review physical stock counts, differences and independent review status.", FINANCE_ROLES, "reconciliation", "Open reconciliation"),
    _menu("business_decision_studio", "Business Decision Studio", "business-decision-studio", "bi-lightbulb", "FINANCE & AUDIT", "Bring order commitments, stock and production plans together for evidence-based decisions.", ("factory_admin", "owner"), "decisions", "Open decision studio"),
)

MENU_BY_KEY = {item["key"]: item for item in WORKSPACE_MENUS}


def _money(paise):
    return f"₹{Decimal(int(paise or 0)) / Decimal(100):,.2f}"


def _number(value):
    return f"{int(value or 0):,}"


def _quantity(milliunits):
    value = f"{Decimal(int(milliunits or 0)) / Decimal(1000):,.3f}"
    return value.rstrip("0").rstrip(".")


def _rows(db, source, role, user_id):
    own_params = (user_id,) if role == "salesman" else ()
    if source in ("orders", "sales", "deliveries", "mission"):
        if source == "mission":
            query = """
                SELECT 'Order review' AS workstream, o.order_number AS record,
                       o.status, o.created_at AS updated_at
                FROM orders o
                WHERE o.status IN ('pending_verification', 'verified')
                UNION ALL
                SELECT 'Production plan', p.name, pl.status, pl.planned_for
                FROM production_plans pl JOIN products p ON p.id = pl.product_id
                WHERE pl.status = 'planned'
                ORDER BY updated_at DESC LIMIT 100
            """
            rows = db.execute(query).fetchall()
            return rows, (
                ("Workstream", "workstream", "text"), ("Record", "record", "text"),
                ("Status", "status", "status"), ("Last update / due date", "updated_at", "date"),
            )
        where_sales = "WHERE o.salesman_id = ?" if role == "salesman" else ""
        if source == "sales":
            where_sales = (where_sales + " AND " if where_sales else "WHERE ") + "i.id IS NOT NULL"
        if source == "deliveries":
            query = f"""
                SELECT d.dispatched_at AS when_at, o.order_number, c.name AS customer,
                       d.quantity_packets, o.status
                FROM dispatches d JOIN orders o ON o.id = d.order_id
                JOIN customers c ON c.id = o.customer_id {where_sales}
                ORDER BY d.dispatched_at DESC, d.id DESC LIMIT 100
            """
            return db.execute(query, own_params).fetchall(), (
                ("Dispatched", "when_at", "date"), ("Order", "order_number", "text"),
                ("Customer", "customer", "text"), ("Packets", "quantity_packets", "number"),
                ("Order status", "status", "status"),
            )
        query = f"""
            SELECT o.order_number, c.name AS customer, o.status, o.created_at,
                   COALESCE(oi.packets, 0) AS packets,
                   COALESCE(i.total_paise, 0) AS invoice_paise,
                   COALESCE(d.packets, 0) AS dispatched_packets
            FROM orders o JOIN customers c ON c.id = o.customer_id
            LEFT JOIN (
                SELECT order_id, SUM(quantity_packets) AS packets
                FROM order_items GROUP BY order_id
            ) oi ON oi.order_id = o.id
            LEFT JOIN invoices i ON i.order_id = o.id
            LEFT JOIN (
                SELECT order_id, SUM(quantity_packets) AS packets
                FROM dispatches GROUP BY order_id
            ) d ON d.order_id = o.id
            {where_sales}
            ORDER BY o.created_at DESC, o.id DESC LIMIT 100
        """
        rows = db.execute(query, own_params).fetchall()
        return rows, (
            ("Order", "order_number", "text"), ("Customer", "customer", "text"),
            ("Status", "status", "status"), ("Created", "created_at", "date"),
            ("Packets", "packets", "number"), ("Invoice total", "invoice_paise", "money"),
            ("Dispatched", "dispatched_packets", "number"),
        )

    if source == "twin":
        rows = db.execute(
            """
            SELECT p.sku, p.name AS product, p.pack_size,
                  COALESCE(finished.packets, 0) AS finished_packets,
                  COALESCE(recipes.materials, 0) AS recipe_materials,
                  COALESCE(plans.planned_packets, 0) AS planned_packets
            FROM products p
            LEFT JOIN (
               SELECT product_id, SUM(quantity_packets) AS packets
               FROM finished_goods_stock_ledger GROUP BY product_id
            ) finished ON finished.product_id = p.id
            LEFT JOIN (
               SELECT product_id, COUNT(*) AS materials
               FROM bom_items GROUP BY product_id
            ) recipes ON recipes.product_id = p.id
            LEFT JOIN (
               SELECT product_id, SUM(planned_packets) AS planned_packets
               FROM production_plans WHERE status = 'planned' GROUP BY product_id
            ) plans ON plans.product_id = p.id
            WHERE p.active = 1 ORDER BY p.name LIMIT 100
            """
        ).fetchall()
        return rows, (
            ("SKU", "sku", "text"), ("Product", "product", "text"),
            ("Pack size", "pack_size", "text"), ("Finished ledger", "finished_packets", "number"),
            ("Recipe materials", "recipe_materials", "number"),
            ("Planned packets", "planned_packets", "number"),
        )

    queries = {
        "order_lines": (
            """
            SELECT o.order_number, c.name AS customer, p.name AS product,
                   oi.quantity_packets, oi.unit_price_paise, oi.gst_rate_basis_points,
                   c.state
            FROM order_items oi JOIN orders o ON o.id = oi.order_id
            JOIN customers c ON c.id = o.customer_id JOIN products p ON p.id = oi.product_id
            WHERE (? = 0 OR o.salesman_id = ?)
            ORDER BY o.created_at DESC, oi.id DESC LIMIT 120
            """,
            (("Order", "order_number", "text"), ("Customer", "customer", "text"),
             ("Product", "product", "text"), ("Qty", "quantity_packets", "number"),
             ("Rate", "unit_price_paise", "money"), ("GST %", "gst_rate_basis_points", "basis_points"),
             ("State", "state", "text")),
        ),
        "customers": (
            """
            SELECT c.name, c.state, COALESCE(summary.orders_count, 0) AS orders_count,
                   COALESCE(summary.invoiced_paise, 0) AS invoiced_paise,
                   COALESCE(summary.balance_paise, 0) AS balance_paise
            FROM customers c
            LEFT JOIN (
                SELECT o.customer_id, COUNT(o.id) AS orders_count,
                       SUM(COALESCE(i.total_paise, 0)) AS invoiced_paise,
                       SUM(MAX(COALESCE(i.total_paise, 0) - COALESCE(paid.amount_paise, 0), 0)) AS balance_paise
                FROM orders o LEFT JOIN invoices i ON i.order_id = o.id
                LEFT JOIN (
                    SELECT order_id, SUM(amount_paise) AS amount_paise
                    FROM payments GROUP BY order_id
                ) paid ON paid.order_id = o.id
                WHERE (? = 0 OR o.salesman_id = ?)
                GROUP BY o.customer_id
            ) summary ON summary.customer_id = c.id
            WHERE (? = 0 OR summary.customer_id IS NOT NULL)
            ORDER BY c.name LIMIT 100
            """,
            (("Customer", "name", "text"), ("State", "state", "text"),
             ("Orders", "orders_count", "number"), ("Invoiced", "invoiced_paise", "money"),
             ("Outstanding", "balance_paise", "money")),
        ),
        "production": (
            """
            SELECT r.run_number, p.name AS product, r.expected_good_packets,
                   r.actual_good_packets, r.damaged_packets,
                   ROUND(100.0 * r.actual_good_packets / NULLIF(r.expected_good_packets, 0), 1) AS yield_pct,
                   r.produced_at, u.display_name AS supervisor
            FROM production_runs r JOIN products p ON p.id = r.product_id
            JOIN users u ON u.id = r.supervisor_id
            ORDER BY r.produced_at DESC, r.id DESC LIMIT 100
            """,
            (("Batch", "run_number", "text"), ("Product", "product", "text"),
             ("Planned", "expected_good_packets", "number"), ("Good", "actual_good_packets", "number"),
             ("Damaged", "damaged_packets", "number"), ("Yield", "yield_pct", "percent"),
             ("Produced", "produced_at", "date"), ("Supervisor", "supervisor", "text")),
        ),
        "performance": (
            """
            SELECT substr(r.produced_at, 1, 7) AS period,
                   COUNT(DISTINCT r.id) AS batches,
                   SUM(r.expected_good_packets) AS planned_packets,
                   SUM(r.actual_good_packets) AS good_packets,
                   ROUND(100.0 * SUM(r.actual_good_packets) /
                         NULLIF(SUM(r.expected_good_packets), 0), 1) AS yield_pct
            FROM production_runs r
            GROUP BY substr(r.produced_at, 1, 7)
            ORDER BY period DESC LIMIT 24
            """,
            (("Month", "period", "date"), ("Batches", "batches", "number"),
             ("Planned packets", "planned_packets", "number"), ("Good packets", "good_packets", "number"),
             ("Yield", "yield_pct", "percent")),
        ),
        "bom": (
            """
            SELECT p.name AS product, m.name AS material, m.unit,
                   b.planned_quantity_milliunits, b.expected_good_packets,
                   m.purchase_price_paise
            FROM bom_items b JOIN products p ON p.id = b.product_id
            JOIN raw_materials m ON m.id = b.raw_material_id
            ORDER BY p.name, m.name LIMIT 100
            """,
            (("Product", "product", "text"), ("Material", "material", "text"),
             ("Planned amount", "planned_quantity_milliunits", "quantity"),
             ("Unit", "unit", "text"), ("Good packets / batch", "expected_good_packets", "number"),
             ("Current unit price", "purchase_price_paise", "money")),
        ),
        "plans": (
            """
            SELECT p.name AS product, pl.planned_packets, pl.planned_for,
                   pl.status, u.display_name AS created_by
            FROM production_plans pl JOIN products p ON p.id = pl.product_id
            JOIN users u ON u.id = pl.created_by
            ORDER BY pl.planned_for, pl.id DESC LIMIT 100
            """,
            (("Product", "product", "text"), ("Planned packets", "planned_packets", "number"),
             ("Plan date", "planned_for", "date"), ("Status", "status", "status"),
             ("Created by", "created_by", "text")),
        ),
        "simulations": (
            """
            SELECT p.name AS product,
                   (SELECT COUNT(*) FROM production_plans pl WHERE pl.product_id = p.id) AS saved_plans,
                   (SELECT COALESCE(SUM(planned_packets), 0) FROM production_plans pl
                    WHERE pl.product_id = p.id AND pl.status = 'planned') AS active_planned_packets,
                   (SELECT COALESCE(SUM(actual_good_packets), 0) FROM production_runs r
                    WHERE r.product_id = p.id) AS historical_good_packets,
                   (SELECT COUNT(*) FROM bom_items b WHERE b.product_id = p.id) AS bom_materials
            FROM products p WHERE p.active = 1 ORDER BY p.name
            """,
            (("Product", "product", "text"), ("Saved plans", "saved_plans", "number"),
             ("Active planned packets", "active_planned_packets", "number"),
             ("Historical good packets", "historical_good_packets", "number"),
             ("BOM materials", "bom_materials", "number")),
        ),
        "capacity": (
            """
            SELECT pl.planned_for, p.name AS product,
                   SUM(pl.planned_packets) AS planned_packets,
                   COALESCE(r.good_packets, 0) AS good_packets,
                   COUNT(pl.id) AS plan_count
            FROM production_plans pl JOIN products p ON p.id = pl.product_id
            LEFT JOIN (
                SELECT product_id, substr(produced_at, 1, 10) AS period,
                       SUM(actual_good_packets) AS good_packets
                FROM production_runs GROUP BY product_id, substr(produced_at, 1, 10)
            ) r ON r.product_id = pl.product_id AND r.period = pl.planned_for
            WHERE pl.status = 'planned'
            GROUP BY pl.planned_for, p.id
            ORDER BY pl.planned_for LIMIT 100
            """,
            (("Plan date", "planned_for", "date"), ("Product", "product", "text"),
             ("Planned packets", "planned_packets", "number"), ("Good packets recorded that day", "good_packets", "number"),
             ("Plan records", "plan_count", "number")),
        ),
        "yield": (
            """
            SELECT r.run_number, p.name AS product, r.expected_good_packets,
                   r.actual_good_packets, r.damaged_packets,
                   ROUND(100.0 * (r.actual_good_packets - r.expected_good_packets) /
                         NULLIF(r.expected_good_packets, 0), 1) AS variance_pct,
                   r.produced_at,
                   (SELECT COUNT(*) FROM production_waste_reasons w
                    WHERE w.production_run_id = r.id) AS waste_events
            FROM production_runs r JOIN products p ON p.id = r.product_id
            ORDER BY r.produced_at DESC, r.id DESC LIMIT 100
            """,
            (("Batch", "run_number", "text"), ("Product", "product", "text"),
             ("Expected", "expected_good_packets", "number"), ("Good", "actual_good_packets", "number"),
             ("Damaged", "damaged_packets", "number"), ("Yield variance", "variance_pct", "percent"),
             ("Waste reason entries", "waste_events", "number"), ("Produced", "produced_at", "date")),
        ),
        "batches": (
            """
            SELECT r.run_number, p.name AS product, r.produced_at,
                   u.display_name AS supervisor, r.actual_good_packets,
                   COUNT(DISTINCT pc.raw_material_id) AS materials_recorded,
                   COUNT(DISTINCT li.lot_id) AS tracked_lots
            FROM production_runs r JOIN products p ON p.id = r.product_id
            JOIN users u ON u.id = r.supervisor_id
            LEFT JOIN production_consumption pc ON pc.production_run_id = r.id
            LEFT JOIN material_lot_issues li ON li.production_run_id = r.id
            GROUP BY r.id ORDER BY r.produced_at DESC, r.id DESC LIMIT 100
            """,
            (("Batch", "run_number", "text"), ("Product", "product", "text"),
             ("Produced", "produced_at", "date"), ("Supervisor", "supervisor", "text"),
             ("Good packets", "actual_good_packets", "number"),
             ("Materials recorded", "materials_recorded", "number"),
             ("Tracked lots", "tracked_lots", "number")),
        ),
        "materials": (
            """
            SELECT m.sku, m.name, m.unit, m.purchase_price_paise,
                   COALESCE(SUM(l.quantity_milliunits), 0) AS balance
            FROM raw_materials m LEFT JOIN material_stock_ledger l ON l.raw_material_id = m.id
            GROUP BY m.id ORDER BY m.name LIMIT 100
            """,
            (("SKU", "sku", "text"), ("Material", "name", "text"), ("Unit", "unit", "text"),
             ("Unit price", "purchase_price_paise", "money"),
             ("Ledger balance", "balance", "quantity")),
        ),
        "finished": (
            """
            SELECT p.sku, p.name, p.pack_size,
                   COALESCE(SUM(l.quantity_packets), 0) AS packets,
                   COUNT(l.id) AS ledger_entries
            FROM products p LEFT JOIN finished_goods_stock_ledger l ON l.product_id = p.id
            GROUP BY p.id ORDER BY p.name LIMIT 100
            """,
            (("SKU", "sku", "text"), ("Product", "name", "text"), ("Pack size", "pack_size", "text"),
             ("Packets on ledger", "packets", "number"), ("Ledger entries", "ledger_entries", "number")),
        ),
        "ledger": (
            """
            SELECT l.created_at AS when_at, 'Raw material' AS stock_type,
                   m.name AS item, quantity_milliunits AS quantity, m.unit,
                   source_type, notes
            FROM material_stock_ledger l JOIN raw_materials m ON m.id = l.raw_material_id
            UNION ALL
            SELECT l.created_at, 'Finished goods', p.name, quantity_packets, 'packets',
                   source_type, notes
            FROM finished_goods_stock_ledger l JOIN products p ON p.id = l.product_id
            ORDER BY when_at DESC LIMIT 150
            """,
            (("Date", "when_at", "date"), ("Stock type", "stock_type", "text"),
             ("Item", "item", "text"), ("Movement", "quantity", "signed_quantity"),
             ("Unit", "unit", "text"), ("Source", "source_type", "status"), ("Notes", "notes", "text")),
        ),
        "journey": (
            """
            SELECT l.lot_number, m.name AS material, p.purchase_number, p.supplier_name,
                   l.received_at, l.expires_on, r.run_number, i.quantity_milliunits, m.unit
            FROM material_lot_issues i JOIN material_lots l ON l.id = i.lot_id
            JOIN raw_materials m ON m.id = l.raw_material_id
            JOIN material_purchases p ON p.id = l.purchase_id
            JOIN production_runs r ON r.id = i.production_run_id
            ORDER BY i.issued_at DESC, i.id DESC LIMIT 100
            """,
            (("Lot", "lot_number", "text"), ("Material", "material", "text"),
             ("Purchase", "purchase_number", "text"), ("Supplier", "supplier_name", "text"),
             ("Received", "received_at", "date"), ("Expiry", "expires_on", "date"),
             ("Issued to batch", "run_number", "text"),
             ("Issued quantity", "quantity_milliunits", "quantity"),
             ("Unit", "unit", "text")),
        ),
        "expiry": (
            """
            SELECT l.lot_number, m.name AS material, m.unit, l.expires_on,
                   l.received_quantity_milliunits
                     - COALESCE((SELECT SUM(i.quantity_milliunits) FROM material_lot_issues i WHERE i.lot_id = l.id), 0)
                     + COALESCE((SELECT SUM(a.quantity_milliunits) FROM material_lot_adjustments a WHERE a.lot_id = l.id), 0)
                     AS remaining_milliunits
            FROM material_lots l JOIN raw_materials m ON m.id = l.raw_material_id
            ORDER BY l.expires_on, l.lot_number LIMIT 100
            """,
            (("Lot", "lot_number", "text"), ("Material", "material", "text"),
             ("Expiry date", "expires_on", "date"), ("Remaining", "remaining_milliunits", "quantity"),
             ("Unit", "unit", "text")),
        ),
        "suppliers": (
            """
            SELECT p.purchase_number, p.supplier_name, p.purchased_at,
                   m.name AS material, pi.quantity_milliunits, m.unit,
                   pi.unit_price_paise,
                   CAST((pi.quantity_milliunits * pi.unit_price_paise + 500) / 1000 AS INTEGER) AS line_total_paise
            FROM material_purchases p JOIN material_purchase_items pi ON pi.purchase_id = p.id
            JOIN raw_materials m ON m.id = pi.raw_material_id
            ORDER BY p.purchased_at DESC, p.id DESC LIMIT 100
            """,
            (("Purchase", "purchase_number", "text"), ("Supplier", "supplier_name", "text"),
             ("Date", "purchased_at", "date"), ("Material", "material", "text"),
             ("Quantity", "quantity_milliunits", "quantity"), ("Unit", "unit", "text"),
             ("Unit price", "unit_price_paise", "money"), ("Line total", "line_total_paise", "money")),
        ),
        "invoices": (
            """
            SELECT i.invoice_number, o.order_number, c.name AS customer, c.state,
                   i.taxable_amount_paise, i.cgst_paise, i.sgst_paise, i.igst_paise,
                   i.total_paise, i.issued_at
            FROM invoices i JOIN orders o ON o.id = i.order_id
            JOIN customers c ON c.id = o.customer_id
            ORDER BY i.issued_at DESC, i.id DESC LIMIT 100
            """,
            (("Invoice", "invoice_number", "text"), ("Order", "order_number", "text"),
             ("Customer", "customer", "text"), ("State", "state", "text"),
             ("Taxable", "taxable_amount_paise", "money"), ("CGST", "cgst_paise", "money"),
             ("SGST", "sgst_paise", "money"), ("IGST", "igst_paise", "money"),
             ("Total", "total_paise", "money"), ("Issued", "issued_at", "date")),
        ),
        "payments": (
            """
            SELECT p.received_at, p.reference, o.order_number, c.name AS customer,
                   p.amount_paise, u.display_name AS received_by
            FROM payments p JOIN orders o ON o.id = p.order_id
            JOIN customers c ON c.id = o.customer_id
            JOIN users u ON u.id = p.received_by
            ORDER BY p.received_at DESC, p.id DESC LIMIT 100
            """,
            (("Received", "received_at", "date"), ("Reference", "reference", "text"),
             ("Order", "order_number", "text"), ("Customer", "customer", "text"),
             ("Amount", "amount_paise", "money"), ("Recorded by", "received_by", "text")),
        ),
        "costs": (
            """
            SELECT p.name AS product, COUNT(DISTINCT r.id) AS batches,
                   SUM(r.actual_good_packets) AS good_packets,
                   SUM(r.labour_cost_paise + r.utilities_cost_paise) AS conversion_cost_paise,
                   SUM(COALESCE(c.material_cost_paise, 0)) AS material_cost_paise,
                   CAST((SUM(r.labour_cost_paise + r.utilities_cost_paise)
                     + SUM(COALESCE(c.material_cost_paise, 0))) /
                     NULLIF(SUM(r.actual_good_packets), 0) AS INTEGER) AS per_packet_paise
            FROM production_runs r JOIN products p ON p.id = r.product_id
            LEFT JOIN (
                SELECT production_run_id,
                       SUM(CAST((actual_quantity_milliunits * unit_cost_paise + 500) / 1000 AS INTEGER)) material_cost_paise
                FROM production_consumption GROUP BY production_run_id
            ) c ON c.production_run_id = r.id
            GROUP BY p.id ORDER BY p.name
            """,
            (("Product", "product", "text"), ("Batches", "batches", "number"),
             ("Good packets", "good_packets", "number"), ("Materials", "material_cost_paise", "money"),
             ("Labour + utilities", "conversion_cost_paise", "money"),
             ("Recorded cost / good packet", "per_packet_paise", "money")),
        ),
        "profit": (
            """
            SELECT 'All recorded business' AS scope,
                   COALESCE((SELECT SUM(total_paise) FROM invoices), 0) AS invoiced_paise,
                   COALESCE((SELECT SUM(CAST((actual_quantity_milliunits * unit_cost_paise + 500) / 1000 AS INTEGER))
                             FROM production_consumption), 0)
                     + COALESCE((SELECT SUM(labour_cost_paise + utilities_cost_paise) FROM production_runs), 0)
                     AS recorded_production_cost_paise
            """,
            (("Scope", "scope", "text"), ("Invoiced sales", "invoiced_paise", "money"),
             ("Recorded production cost", "recorded_production_cost_paise", "money")),
        ),
        "cashflow": (
            """
            SELECT period, SUM(receipts_paise) AS receipts_paise,
                   SUM(purchases_paise) AS purchases_paise,
                   SUM(receipts_paise - purchases_paise) AS net_recorded_cash_paise
            FROM (
                SELECT substr(received_at, 1, 7) AS period, SUM(amount_paise) AS receipts_paise, 0 AS purchases_paise
                FROM payments GROUP BY substr(received_at, 1, 7)
                UNION ALL
                SELECT substr(p.purchased_at, 1, 7),
                       0,
                       SUM(CAST((pi.quantity_milliunits * pi.unit_price_paise + 500) / 1000 AS INTEGER))
                FROM material_purchases p JOIN material_purchase_items pi ON pi.purchase_id = p.id
                GROUP BY substr(p.purchased_at, 1, 7)
            ) GROUP BY period ORDER BY period DESC LIMIT 24
            """,
            (("Month", "period", "date"), ("Customer receipts", "receipts_paise", "money"),
             ("Material purchases", "purchases_paise", "money"),
             ("Net recorded cash", "net_recorded_cash_paise", "money")),
        ),
        "audit": (
            """
            SELECT e.created_at, e.action, e.entity_type, e.entity_id,
                   COALESCE(u.display_name, 'System') AS actor
            FROM audit_events e LEFT JOIN users u ON u.id = e.user_id
            ORDER BY e.created_at DESC, e.id DESC LIMIT 150
            """,
            (("Timestamp", "created_at", "date"), ("Event", "action", "text"),
             ("Record type", "entity_type", "text"), ("Record ID", "entity_id", "text"),
             ("Actor", "actor", "text")),
        ),
        "reconciliation": (
            """
            SELECT s.counted_at, s.stock_type,
                   CASE WHEN s.stock_type = 'raw_material' THEN m.name ELSE p.name END AS item,
                   s.ledger_quantity, s.counted_quantity, s.difference, s.status,
                   COALESCE(u.display_name, '—') AS reviewer
            FROM stock_reconciliations s
            LEFT JOIN raw_materials m ON s.stock_type = 'raw_material' AND m.id = s.item_id
            LEFT JOIN products p ON s.stock_type = 'finished_good' AND p.id = s.item_id
            LEFT JOIN users u ON u.id = s.reviewed_by
            ORDER BY s.counted_at DESC, s.id DESC LIMIT 100
            """,
            (("Counted", "counted_at", "date"), ("Type", "stock_type", "text"),
             ("Item", "item", "text"), ("Ledger", "ledger_quantity", "number"),
             ("Physical count", "counted_quantity", "number"), ("Difference", "difference", "signed_quantity"),
             ("Review status", "status", "status"), ("Reviewed by", "reviewer", "text")),
        ),
        "decisions": (
            """
            SELECT o.order_number, c.name AS customer, p.name AS product, o.status,
                   oi.quantity_packets AS order_packets,
                   COALESCE(stock.packets, 0) AS current_finished_stock,
                   COALESCE(plans.packets, 0) AS planned_packets,
                   CASE WHEN line_counts.lines > 1 THEN 'Line-level only; order has multiple products'
                        ELSE 'Single-product order line' END AS scope_note
            FROM orders o JOIN customers c ON c.id = o.customer_id
            JOIN order_items oi ON oi.order_id = o.id
            JOIN products p ON p.id = oi.product_id
            LEFT JOIN (
                SELECT product_id, SUM(quantity_packets) AS packets
                FROM finished_goods_stock_ledger GROUP BY product_id
            ) stock ON stock.product_id = oi.product_id
            LEFT JOIN (
                SELECT product_id, SUM(planned_packets) AS packets
                FROM production_plans WHERE status = 'planned' GROUP BY product_id
            ) plans ON plans.product_id = oi.product_id
            JOIN (
                SELECT order_id, COUNT(*) AS lines FROM order_items GROUP BY order_id
            ) line_counts ON line_counts.order_id = o.id
            WHERE o.status NOT IN ('cancelled', 'dispatched')
            ORDER BY o.created_at, o.id, oi.id LIMIT 150
            """,
            (("Order", "order_number", "text"), ("Customer", "customer", "text"),
             ("Product", "product", "text"), ("Status", "status", "status"),
             ("Order packets", "order_packets", "number"),
             ("Ledger stock", "current_finished_stock", "number"),
             ("Planned packets", "planned_packets", "number"), ("Scope", "scope_note", "text")),
        ),
    }
    if source not in queries:
        return [], ()
    query, columns = queries[source]
    if source in ("order_lines", "customers"):
        args = (user_id if role == "salesman" else 0, user_id if role == "salesman" else 0)
        if source == "customers":
            args = (*args, user_id if role == "salesman" else 0)
    else:
        args = ()
    return db.execute(query, args).fetchall(), columns


def _summary(db, source, role, user_id):
    totals = {
        "orders": ("Orders", "SELECT COUNT(*) FROM orders"),
        "sales": ("Invoiced orders", "SELECT COUNT(*) FROM invoices"),
        "order_lines": ("Order lines", "SELECT COUNT(*) FROM order_items"),
        "customers": ("Customers", "SELECT COUNT(*) FROM customers"),
        "deliveries": ("Dispatch events", "SELECT COUNT(*) FROM dispatches"),
        "production": ("Production batches", "SELECT COUNT(*) FROM production_runs"),
        "bom": ("Recipe lines", "SELECT COUNT(*) FROM bom_items"),
        "plans": ("Production plans", "SELECT COUNT(*) FROM production_plans WHERE status = 'planned'"),
        "yield": ("Batches analyzed", "SELECT COUNT(*) FROM production_runs"),
        "batches": ("Batch passports", "SELECT COUNT(*) FROM production_runs"),
        "materials": ("Raw materials", "SELECT COUNT(*) FROM raw_materials WHERE active = 1"),
        "finished": ("Products tracked", "SELECT COUNT(*) FROM products WHERE active = 1"),
        "ledger": ("Ledger entries", "SELECT (SELECT COUNT(*) FROM material_stock_ledger) + (SELECT COUNT(*) FROM finished_goods_stock_ledger)"),
        "journey": ("Tracked lot issues", "SELECT COUNT(*) FROM material_lot_issues"),
        "expiry": ("Tracked lots", "SELECT COUNT(*) FROM material_lots"),
        "suppliers": ("Purchase lines", "SELECT COUNT(*) FROM material_purchase_items"),
        "invoices": ("GST invoices", "SELECT COUNT(*) FROM invoices"),
        "payments": ("Payment records", "SELECT COUNT(*) FROM payments"),
        "costs": ("Products with saved costs", "SELECT COUNT(DISTINCT product_id) FROM production_runs"),
        "profit": ("Invoiced sales", "SELECT COALESCE(SUM(total_paise), 0) FROM invoices"),
        "cashflow": ("Recorded receipts", "SELECT COALESCE(SUM(amount_paise), 0) FROM payments"),
        "audit": ("Audit events", "SELECT COUNT(*) FROM audit_events"),
        "reconciliation": ("Stock counts", "SELECT COUNT(*) FROM stock_reconciliations"),
        "decisions": ("Open orders", "SELECT COUNT(*) FROM orders WHERE status NOT IN ('cancelled', 'dispatched')"),
        "mission": ("Open work items", "SELECT (SELECT COUNT(*) FROM orders WHERE status IN ('pending_verification', 'verified', 'invoiced', 'partially_dispatched')) + (SELECT COUNT(*) FROM production_plans WHERE status = 'planned')"),
        "performance": ("Production months", "SELECT COUNT(DISTINCT substr(produced_at, 1, 7)) FROM production_runs"),
        "simulations": ("Active production plans", "SELECT COUNT(*) FROM production_plans WHERE status = 'planned'"),
        "capacity": ("Plan dates", "SELECT COUNT(DISTINCT planned_for) FROM production_plans WHERE status = 'planned'"),
        "twin": ("Connected products", "SELECT COUNT(*) FROM products WHERE active = 1"),
    }
    label, query = totals.get(source, ("Saved records", "SELECT 0"))
    if role == "salesman":
        scoped_queries = {
            "orders": ("My orders", "SELECT COUNT(*) FROM orders WHERE salesman_id = ?"),
            "sales": ("My invoiced orders", "SELECT COUNT(*) FROM invoices i JOIN orders o ON o.id = i.order_id WHERE o.salesman_id = ?"),
            "order_lines": ("My order lines", "SELECT COUNT(*) FROM order_items i JOIN orders o ON o.id = i.order_id WHERE o.salesman_id = ?"),
            "customers": ("My customers", "SELECT COUNT(DISTINCT customer_id) FROM orders WHERE salesman_id = ?"),
            "deliveries": ("My dispatch events", "SELECT COUNT(*) FROM dispatches d JOIN orders o ON o.id = d.order_id WHERE o.salesman_id = ?"),
        }
        if source in scoped_queries:
            label, query = scoped_queries[source]
            value = db.execute(query, (user_id,)).fetchone()[0] or 0
            return label, _number(value)
    value = db.execute(query).fetchone()[0] or 0
    if source in ("profit", "cashflow"):
        value = _money(value)
    else:
        value = _number(value)
    return label, value


def _format_row(row, columns):
    result = {}
    for label, key, kind in columns:
        value = row[key]
        if kind == "money":
            value = _money(value)
        elif kind == "number":
            value = _number(value)
        elif kind == "quantity":
            value = _quantity(value)
        elif kind == "basis_points":
            value = f"{Decimal(int(value or 0)) / Decimal(100):.2f}%"
        elif kind == "percent":
            value = "—" if value is None else f"{float(value):.1f}%"
        elif kind == "signed_quantity":
            value = _number(value) if value is None or value >= 0 else f"−{_number(abs(value))}"
        elif kind == "date":
            value = str(value or "—").replace("T", " ")[:16]
        elif kind == "status":
            value = str(value or "—").replace("_", " ").title()
        result[label] = value if value not in (None, "") else "—"
    return result


def _workspace_context(menu):
    db = get_db()
    rows, columns = _rows(db, menu["source"], current_user.role, current_user.id)
    summary_label, summary_value = _summary(db, menu["source"], current_user.role, current_user.id)
    row_count = len(rows)
    metrics = [
        {
            "label": summary_label,
            "value": summary_value,
            "caption": "Calculated from saved application records.",
            "icon": menu["icon"],
        },
        {
            "label": "Rows shown",
            "value": _number(row_count),
            "caption": "Latest matching records in this view.",
            "icon": "bi-table",
        },
    ]
    if menu["source"] in ("orders", "sales", "order_lines", "customers", "deliveries", "decisions", "mission"):
        pending = db.execute(
            "SELECT COUNT(*) FROM orders WHERE status IN ('pending_verification', 'verified')"
        ).fetchone()[0]
        metrics.append({
            "label": "Awaiting review",
            "value": _number(pending),
            "caption": "Orders pending verification or approval.",
            "icon": "bi-hourglass-split",
        })
    elif menu["source"] in ("production", "performance", "yield", "batches", "plans", "simulations", "capacity"):
        yield_row = db.execute(
            """
            SELECT SUM(actual_good_packets), SUM(expected_good_packets)
            FROM production_runs
            """
        ).fetchone()
        ratio = (
            f"{yield_row[0] * 100 / yield_row[1]:.1f}%"
            if yield_row[1]
            else "—"
        )
        metrics.append({
            "label": "Saved yield",
            "value": ratio,
            "caption": "Recorded good output divided by planned output.",
            "icon": "bi-speedometer2",
        })
    elif menu["source"] in ("materials", "finished", "ledger", "journey", "expiry"):
        balance = db.execute(
            "SELECT COALESCE(SUM(quantity_packets), 0) FROM finished_goods_stock_ledger"
        ).fetchone()[0]
        metrics.append({
            "label": "Finished stock",
            "value": f"{_number(balance)} pkts",
            "caption": "Net balance from the finished-goods ledger.",
            "icon": "bi-box-seam",
        })
    elif menu["source"] in ("invoices", "payments", "costs", "profit", "cashflow", "audit", "reconciliation"):
        total = db.execute("SELECT COALESCE(SUM(total_paise), 0) FROM invoices").fetchone()[0]
        metrics.append({
            "label": "Invoiced value",
            "value": _money(total),
            "caption": "Sum of saved GST invoice totals.",
            "icon": "bi-receipt",
        })
    else:
        material_rows = db.execute(
            """
            SELECT m.name, m.unit, COALESCE(SUM(l.quantity_milliunits), 0) AS balance
            FROM raw_materials m LEFT JOIN material_stock_ledger l ON l.raw_material_id = m.id
            GROUP BY m.id ORDER BY m.name LIMIT 6
            """
        ).fetchall()
        metrics.append({
            "label": "Materials tracked",
            "value": _number(len(material_rows)),
            "caption": "Materials with their ledger balances shown below.",
            "icon": "bi-boxes",
        })
    return {
        "metrics": metrics,
        "columns": [column[0] for column in columns],
        "rows": [_format_row(row, columns) for row in rows],
        "empty": "No matching records have been saved yet. This view will populate as authorized users record business activity.",
        "read_only": current_user.role == "accountant_auditor",
    }


@workspace_bp.app_context_processor
def inject_workspace_navigation():
    available = [
        dict(item)
        for item in WORKSPACE_MENUS
        if current_user.is_authenticated and current_user.role in item["roles"]
    ]
    if available:
        db = get_db()
        mission_count = db.execute(
            """
            SELECT (SELECT COUNT(*) FROM orders WHERE status IN ('pending_verification', 'verified'))
                 + (SELECT COUNT(*) FROM production_plans WHERE status = 'planned')
            """
        ).fetchone()[0]
        delivery_count = db.execute(
            "SELECT COUNT(*) FROM orders WHERE status IN ('invoiced', 'partially_dispatched')"
        ).fetchone()[0]
        for item in available:
            if item["key"] == "mission_control" and mission_count:
                item["badge"] = min(int(mission_count), 99)
            elif item["key"] == "delivery_tracking" and delivery_count:
                item["badge"] = min(int(delivery_count), 99)
    return {
        "workspace_menus": available,
        "role_labels": ROLE_LABELS,
    }


def _primary_destination(source, role):
    if source in ("orders", "sales", "order_lines", "customers", "deliveries", "decisions"):
        return "/orders/intelligence", True
    if source in ("production", "performance", "bom", "plans", "simulations", "capacity", "yield", "batches"):
        return "/production/intelligence", True
    if source == "costs":
        if role == "production_supervisor":
            return "/production/intelligence", True
        return "/finance/intelligence", role in FINANCE_ROLES
    if source in ("twin", "materials", "ledger", "journey", "expiry", "finished"):
        if role == "salesman":
            return "/orders/intelligence", True
        return "/inventory/intelligence", role in OPS_ROLES
    if source in ("mission", "decisions"):
        return (
            ("/production/intelligence", True)
            if role == "production_supervisor"
            else ("/finance/intelligence", role in FINANCE_ROLES)
        )
    return "/finance/intelligence", role in FINANCE_ROLES


def _build_view(menu):
    def view():
        primary_href, can_open_primary = _primary_destination(
            menu["source"], current_user.role
        )
        return render_template(
            "workspace/page.html",
            page_title=menu["label"],
            menu=menu,
            workspace_data=_workspace_context(menu),
            primary_href=primary_href,
            can_open_primary=can_open_primary,
        )

    view.__name__ = f"show_{menu['key']}"
    return view


for _item in WORKSPACE_MENUS:
    if _item["key"] in ("factory_overview", "order_intelligence"):
        continue
    workspace_bp.add_url_rule(
        f"/{_item['slug']}",
        endpoint=_item["key"],
        view_func=role_required(*_item["roles"])(_build_view(_item)),
        methods=("GET",),
    )

import uuid
from datetime import date, datetime, timezone
from decimal import Decimal

from flask import current_app

from app.bom import current_bom_items
from app.db import get_db

ACTIVE_ORDER_STATUSES = (
    "pending_verification",
    "verified",
    "approved",
    "invoiced",
    "partially_dispatched",
)


def _scalar(db, query, parameters=()):
    row = db.execute(query, parameters).fetchone()
    return row[0] if row is not None and row[0] is not None else 0


def _money(paise):
    amount = Decimal(int(paise or 0)) / Decimal(100)
    return f"₹{amount:,.2f}"


def _quantity(milliunits):
    value = f"{Decimal(int(milliunits or 0)) / Decimal(1000):,.3f}"
    return value.rstrip("0").rstrip(".")


def _today():
    return datetime.now(timezone.utc).date()


def _parse_target_date(value):
    try:
        target = date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Choose a valid requested date.") from None
    if target < _today():
        raise ValueError("The requested date cannot be in the past.")
    return target


def _parse_integer(value, message):
    try:
        numeric = Decimal(str(value))
    except (TypeError, ValueError, ArithmeticError):
        raise ValueError(message) from None
    if not numeric.is_finite() or numeric != numeric.to_integral_value():
        raise ValueError(message)
    return int(numeric)


def _parse_requested_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError("Choose a valid requested date.") from None


def _active_orders_for_product(db, product_id):
    placeholders = ", ".join("?" for _ in ACTIVE_ORDER_STATUSES)
    return db.execute(
        f"""
        SELECT o.id AS order_id, o.order_number, o.status,
               c.name AS customer_name,
               COALESCE(SUM(oi.quantity_packets), 0) AS ordered_packets,
               CASE WHEN product_counts.product_count = 1
                    THEN COALESCE(dispatched.quantity_packets, 0)
                    ELSE 0 END AS dispatched_packets,
               product_counts.product_count
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        JOIN order_items oi ON oi.order_id = o.id
        JOIN (
            SELECT order_id, COUNT(DISTINCT product_id) AS product_count
            FROM order_items
            GROUP BY order_id
        ) product_counts ON product_counts.order_id = o.id
        LEFT JOIN (
            SELECT order_id, SUM(quantity_packets) AS quantity_packets
            FROM dispatches
            GROUP BY order_id
        ) dispatched ON dispatched.order_id = o.id
        WHERE oi.product_id = ?
          AND o.status IN ({placeholders})
        GROUP BY o.id
        ORDER BY o.created_at, o.id
        """,
        (product_id, *ACTIVE_ORDER_STATUSES),
    ).fetchall()


def _remaining_packets(order):
    return max(0, int(order["ordered_packets"]) - int(order["dispatched_packets"]))


def _product_balance(db, product_id):
    return _scalar(
        db,
        """
        SELECT COALESCE(SUM(quantity_packets), 0)
        FROM finished_goods_stock_ledger
        WHERE product_id = ?
        """,
        (product_id,),
    )


def _planned_production(db, product_id, requested_by=None):
    parameters = [product_id, _today().isoformat()]
    date_filter = ""
    if requested_by is not None:
        date_filter = "AND planned_for <= ?"
        parameters.append(requested_by.isoformat())
    return db.execute(
        f"""
        SELECT id, planned_packets, planned_for
        FROM production_plans
        WHERE product_id = ?
          AND status = 'planned'
          AND planned_for >= ?
          {date_filter}
        ORDER BY planned_for, id
        """,
        parameters,
    ).fetchall()


def _promise_for_product(db, product_id, quantity_packets, requested_by):
    stock = int(_product_balance(db, product_id))
    active_orders = _active_orders_for_product(db, product_id)
    committed_packets = sum(_remaining_packets(order) for order in active_orders)
    ambiguous_dispatches = any(
        int(order["product_count"]) > 1 for order in active_orders
    )
    available_now = max(0, stock - committed_packets)

    plans = _planned_production(db, product_id)
    fulfillment_date = None
    if available_now >= quantity_packets:
        fulfillment_date = _today()
    else:
        projected = available_now
        existing_backlog_not_covered = max(0, committed_packets - stock)
        for plan in plans:
            plan_packets = int(plan["planned_packets"])
            backlog_coverage = min(existing_backlog_not_covered, plan_packets)
            existing_backlog_not_covered -= backlog_coverage
            projected += plan_packets - backlog_coverage
            if projected >= quantity_packets:
                fulfillment_date = date.fromisoformat(plan["planned_for"])
                break

    plans_by_requested_date = _planned_production(
        db, product_id, requested_by=requested_by
    )
    available_by_requested_date = max(
        0,
        stock
        + sum(int(plan["planned_packets"]) for plan in plans_by_requested_date)
        - committed_packets,
    )
    can_fulfill = (
        fulfillment_date is not None
        and fulfillment_date <= requested_by
    )
    shortfall = max(0, quantity_packets - available_by_requested_date)

    if fulfillment_date is None:
        status = "Shortfall"
    elif fulfillment_date <= _today():
        status = "Available now"
    elif fulfillment_date <= requested_by:
        status = "Planned production"
    else:
        status = "After requested date"

    return {
        "status": status,
        "can_fulfill": can_fulfill,
        "requested_packets": quantity_packets,
        "finished_stock_packets": stock,
        "committed_packets": committed_packets,
        "dispatch_data_ambiguous": ambiguous_dispatches,
        "available_now_packets": available_now,
        "available_by_requested_date_packets": available_by_requested_date,
        "planned_by_requested_date_packets": sum(
            int(plan["planned_packets"]) for plan in plans_by_requested_date
        ),
        "shortfall_packets": shortfall,
        "fulfillment_date": (
            fulfillment_date.isoformat() if fulfillment_date is not None else None
        ),
        "requested_by": requested_by.isoformat(),
    }


def _customer_outstanding(db, customer_id):
    return _scalar(
        db,
        """
        SELECT COALESCE(SUM(MAX(i.total_paise - COALESCE(paid.total_paise, 0), 0)), 0)
        FROM invoices i
        JOIN orders o ON o.id = i.order_id
        LEFT JOIN (
            SELECT order_id, SUM(amount_paise) AS total_paise
            FROM payments
            GROUP BY order_id
        ) paid ON paid.order_id = i.order_id
        WHERE o.customer_id = ?
        """,
        (customer_id,),
    )


def _tax_summary(taxable_paise, gst_rate_basis_points, customer_state):
    total_gst = (
        taxable_paise * gst_rate_basis_points + 5000
    ) // 10000
    local_state = current_app.config.get("GST_STATE", "Tamil Nadu").strip().casefold()
    is_interstate = customer_state.strip().casefold() != local_state
    if is_interstate:
        return {
            "type": "IGST",
            "cgst_paise": 0,
            "sgst_paise": 0,
            "igst_paise": total_gst,
            "total_paise": taxable_paise + total_gst,
        }
    cgst = total_gst // 2
    sgst = total_gst - cgst
    return {
        "type": "CGST + SGST",
        "cgst_paise": cgst,
        "sgst_paise": sgst,
        "igst_paise": 0,
        "total_paise": taxable_paise + cgst + sgst,
    }


def calculate_order_impact(product_id, customer_id, quantity_packets, requested_by):
    db = get_db()
    identifier_error = "Choose a product, customer, and whole-packet quantity."
    product_id = _parse_integer(product_id, identifier_error)
    customer_id = _parse_integer(customer_id, identifier_error)
    quantity_packets = _parse_integer(quantity_packets, identifier_error)
    if quantity_packets < 1 or quantity_packets > 1_000_000:
        raise ValueError("Order quantity must be between 1 and 1,000,000 packets.")

    requested_date = _parse_target_date(requested_by)
    product = db.execute(
        """
        SELECT id, name, selling_price_paise, gst_rate_basis_points
        FROM products
        WHERE id = ? AND active = 1
        """,
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError("That product is no longer available.")
    customer = db.execute(
        "SELECT id, name, state FROM customers WHERE id = ?",
        (customer_id,),
    ).fetchone()
    if customer is None:
        raise ValueError("That customer is no longer available.")

    promise = _promise_for_product(
        db, product_id, quantity_packets, requested_date
    )
    production_packets = max(
        0,
        quantity_packets - promise["available_by_requested_date_packets"],
    )
    material_rows = current_bom_items(db, product_id)

    materials = []
    for row in material_rows:
        required_milliunits = (
            int(row["planned_quantity_milliunits"]) * production_packets
            + int(row["expected_good_packets"])
            - 1
        ) // int(row["expected_good_packets"])
        balance = _scalar(
            db,
            """
            SELECT COALESCE(SUM(quantity_milliunits), 0)
            FROM material_stock_ledger
            WHERE raw_material_id = ?
            """,
            (row["raw_material_id"],),
        )
        materials.append(
            {
                "name": row["name"],
                "unit": row["unit"],
                "required_milliunits": required_milliunits,
                "required": f"{_quantity(required_milliunits)} {row['unit']}",
                "balance": f"{_quantity(balance)} {row['unit']}",
                "remaining": (
                    f"{_quantity(balance - required_milliunits)} {row['unit']}"
                ),
                "sufficient": balance >= required_milliunits,
                "estimated_cost_paise": (
                    required_milliunits * int(row["purchase_price_paise"]) + 999
                )
                // 1000,
                "estimated_cost": _money(
                    (
                        required_milliunits
                        * int(row["purchase_price_paise"])
                        + 999
                    )
                    // 1000
                ),
            }
        )

    taxable_paise = quantity_packets * int(product["selling_price_paise"])
    tax = _tax_summary(
        taxable_paise,
        int(product["gst_rate_basis_points"]),
        customer["state"],
    )
    outstanding_paise = _customer_outstanding(db, customer_id)
    gross_stock = int(promise["finished_stock_packets"])
    after_order = max(
        0,
        gross_stock
        + promise["planned_by_requested_date_packets"]
        - promise["committed_packets"]
        - quantity_packets,
    )
    return {
        "product": product["name"],
        "customer": customer["name"],
        "quantity_packets": quantity_packets,
        "requested_by": requested_date.isoformat(),
        "promise": promise,
        "production_packets_to_plan": production_packets,
        "finished_goods": {
            "current_packets": gross_stock,
            "after_existing_orders_and_new_order_packets": after_order,
            "available_by_requested_date_packets": promise[
                "available_by_requested_date_packets"
            ],
        },
        "materials": materials,
        "bom_available": bool(material_rows),
        "all_materials_available": all(item["sufficient"] for item in materials),
        "estimated_invoice": {
            "taxable_paise": taxable_paise,
            "taxable": _money(taxable_paise),
            **tax,
            "total": _money(tax["total_paise"]),
        },
        "customer_outstanding": {
            "current_paise": outstanding_paise,
            "current": _money(outstanding_paise),
            "after_estimated_invoice_paise": (
                outstanding_paise + tax["total_paise"]
            ),
            "after_estimated_invoice": _money(
                outstanding_paise + tax["total_paise"]
            ),
        },
        "simulation_only": True,
        "dispatch_data_ambiguous": promise["dispatch_data_ambiguous"],
    }


def _order_conflicts(db):
    placeholders = ", ".join("?" for _ in ACTIVE_ORDER_STATUSES)
    rows = db.execute(
        f"""
        WITH product_counts AS (
            SELECT order_id, COUNT(DISTINCT product_id) AS product_count
            FROM order_items
            GROUP BY order_id
        ),
        order_lines AS (
            SELECT order_id, product_id, SUM(quantity_packets) AS quantity_packets
            FROM order_items
            GROUP BY order_id, product_id
        ),
        dispatch_totals AS (
            SELECT order_id, SUM(quantity_packets) AS quantity_packets
            FROM dispatches
            GROUP BY order_id
        )
        SELECT p.id AS product_id, p.name AS product_name,
               COUNT(DISTINCT o.id) AS order_count,
               COALESCE(SUM(MAX(
                   order_lines.quantity_packets -
                   CASE WHEN product_counts.product_count = 1
                        THEN COALESCE(dispatch_totals.quantity_packets, 0)
                        ELSE 0 END,
                   0
               )), 0) AS demand_packets,
               COALESCE(stock.balance_packets, 0) AS stock_packets,
               COALESCE(planned.planned_packets, 0) AS planned_packets,
               GROUP_CONCAT(DISTINCT o.order_number) AS order_numbers,
               SUM(CASE WHEN product_counts.product_count > 1 THEN 1 ELSE 0 END)
                   AS ambiguous_dispatch_orders
        FROM orders o
        JOIN order_lines ON order_lines.order_id = o.id
        JOIN products p ON p.id = order_lines.product_id
        JOIN product_counts ON product_counts.order_id = o.id
        LEFT JOIN dispatch_totals ON dispatch_totals.order_id = o.id
        LEFT JOIN (
            SELECT product_id, SUM(quantity_packets) AS balance_packets
            FROM finished_goods_stock_ledger
            GROUP BY product_id
        ) stock ON stock.product_id = p.id
        LEFT JOIN (
            SELECT product_id, SUM(planned_packets) AS planned_packets
            FROM production_plans
            WHERE status = 'planned' AND planned_for >= ?
            GROUP BY product_id
        ) planned ON planned.product_id = p.id
        WHERE o.status IN ({placeholders})
        GROUP BY p.id
        HAVING COALESCE(SUM(MAX(
            order_lines.quantity_packets -
            CASE WHEN product_counts.product_count = 1
                 THEN COALESCE(dispatch_totals.quantity_packets, 0)
                 ELSE 0 END,
            0
        )), 0) > COALESCE(stock.balance_packets, 0)
             + COALESCE(planned.planned_packets, 0)
        ORDER BY p.name
        """,
        (_today().isoformat(), *ACTIVE_ORDER_STATUSES),
    ).fetchall()
    conflicts = []
    for row in rows:
        order_count = int(row["order_count"])
        shortage = int(row["demand_packets"]) - int(row["stock_packets"]) - int(
            row["planned_packets"]
        )
        conflicts.append(
            {
                "product": row["product_name"],
                "orders": row["order_numbers"].split(","),
                "order_count": order_count,
                "demand_packets": int(row["demand_packets"]),
                "stock_packets": int(row["stock_packets"]),
                "planned_packets": int(row["planned_packets"]),
                "shortage_packets": shortage,
                "competing": order_count > 1,
                "ambiguous_dispatch_orders": int(
                    row["ambiguous_dispatch_orders"] or 0
                ),
            }
        )
    return conflicts


def get_order_intelligence_workspace():
    db = get_db()
    products = db.execute(
        """
        SELECT p.id, p.name, p.pack_size, p.selling_price_paise,
               p.gst_rate_basis_points,
               CASE WHEN EXISTS (
                    SELECT 1 FROM bom_versions v
                    WHERE v.product_id = p.id AND v.status = 'approved'
               ) THEN (
                    SELECT COUNT(*)
                    FROM bom_version_items i
                    JOIN bom_versions v ON v.id = i.bom_version_id
                    WHERE v.product_id = p.id AND v.status = 'approved'
                      AND v.version_number = (
                          SELECT MAX(v2.version_number)
                          FROM bom_versions v2
                          WHERE v2.product_id = p.id AND v2.status = 'approved'
                      )
               ) ELSE COUNT(b.id) END AS bom_material_count
        FROM products p
        LEFT JOIN bom_items b ON b.product_id = p.id
        WHERE p.active = 1
        GROUP BY p.id
        ORDER BY p.name
        """
    ).fetchall()
    customers = db.execute(
        "SELECT id, name, state FROM customers ORDER BY name"
    ).fetchall()
    plans = db.execute(
        """
        SELECT pp.id, pp.planned_packets, pp.planned_for,
               p.name AS product_name,
               u.display_name AS planner_name
        FROM production_plans pp
        JOIN products p ON p.id = pp.product_id
        JOIN users u ON u.id = pp.created_by
        WHERE pp.status = 'planned' AND pp.planned_for >= ?
        ORDER BY pp.planned_for, pp.id
        LIMIT 20
        """,
        (_today().isoformat(),),
    ).fetchall()
    return {
        "products": [
            {
                "id": row["id"],
                "name": row["name"],
                "pack_size": row["pack_size"],
                "unit_price": _money(row["selling_price_paise"]),
                "bom_material_count": row["bom_material_count"],
            }
            for row in products
        ],
        "customers": [
            {"id": row["id"], "name": row["name"], "state": row["state"]}
            for row in customers
        ],
        "plans": [
            {
                "id": row["id"],
                "product": row["product_name"],
                "planned_packets": row["planned_packets"],
                "planned_for": row["planned_for"],
                "planner": row["planner_name"],
            }
            for row in plans
        ],
        "conflicts": _order_conflicts(db),
        "today": _today().isoformat(),
    }


def sync_offline_order(user_id, payload):
    try:
        client_order_id = str(uuid.UUID(str(payload.get("client_order_id", ""))))
        customer_id = _parse_integer(payload.get("customer_id"), "invalid identifier")
        product_id = _parse_integer(payload.get("product_id"), "invalid identifier")
        quantity_packets = _parse_integer(
            payload.get("quantity_packets"), "invalid quantity"
        )
        requested_by = _parse_requested_date(payload.get("requested_by"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError(
            "This saved order is incomplete or invalid. Review its customer, product, quantity, and requested date."
        ) from None
    if quantity_packets < 1 or quantity_packets > 1_000_000:
        raise ValueError("Order quantity must be between 1 and 1,000,000 packets.")

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    existing = db.execute(
        """
        SELECT s.order_id, o.order_number
        FROM offline_order_submissions s
        JOIN orders o ON o.id = s.order_id
        WHERE s.user_id = ? AND s.client_order_id = ?
        """,
        (user_id, client_order_id),
    ).fetchone()
    if existing is not None:
        db.commit()
        return {
            "order_id": existing["order_id"],
            "order_number": existing["order_number"],
            "duplicate": True,
        }

    customer = db.execute(
        "SELECT id FROM customers WHERE id = ?", (customer_id,)
    ).fetchone()
    product = db.execute(
        """
        SELECT id, selling_price_paise, gst_rate_basis_points
        FROM products
        WHERE id = ? AND active = 1
        """,
        (product_id,),
    ).fetchone()
    if customer is None or product is None:
        db.rollback()
        raise ValueError(
            "The selected customer or product is no longer available. Keep the saved order and refresh the catalog."
        )

    now = datetime.now(timezone.utc).isoformat()
    order_number = f"ORD-{_today():%Y%m%d}-{uuid.uuid4().hex[:8].upper()}"
    cursor = db.execute(
        """
        INSERT INTO orders
            (order_number, customer_id, salesman_id, status, created_at, updated_at)
        VALUES (?, ?, ?, 'pending_verification', ?, ?)
        """,
        (order_number, customer_id, user_id, now, now),
    )
    order_id = cursor.lastrowid
    db.execute(
        """
        INSERT INTO order_items
            (order_id, product_id, quantity_packets, unit_price_paise, gst_rate_basis_points)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            order_id,
            product_id,
            quantity_packets,
            product["selling_price_paise"],
            product["gst_rate_basis_points"],
        ),
    )
    db.execute(
        """
        INSERT INTO offline_order_submissions
            (user_id, client_order_id, order_id, requested_by, synced_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (user_id, client_order_id, order_id, requested_by.isoformat(), now),
    )
    from app.db import record_audit_event

    record_audit_event(
        db,
        user_id,
        "order.created_from_offline_vault",
        "order",
        order_id,
        {
            "order_number": order_number,
            "client_order_id": client_order_id,
            "status": "pending_verification",
            "quantity_packets": quantity_packets,
            "requested_by": requested_by.isoformat(),
        },
    )
    db.commit()
    return {
        "order_id": order_id,
        "order_number": order_number,
        "duplicate": False,
    }


def add_production_plan(product_id, planned_packets, planned_for, user_id):
    product_id = _parse_integer(product_id, "Choose an available product.")
    planned_packets = _parse_integer(
        planned_packets, "Choose a whole-packet planned quantity."
    )
    plan_date = _parse_target_date(planned_for)
    if planned_packets < 1 or planned_packets > 1_000_000:
        raise ValueError("Planned output must be between 1 and 1,000,000 packets.")

    db = get_db()
    product = db.execute(
        "SELECT id FROM products WHERE id = ? AND active = 1",
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError("That product is no longer available.")
    now = datetime.now(timezone.utc).isoformat()
    cursor = db.execute(
        """
        INSERT INTO production_plans
            (product_id, planned_packets, planned_for, status, created_by, created_at, updated_at)
        VALUES (?, ?, ?, 'planned', ?, ?, ?)
        """,
        (product_id, planned_packets, plan_date.isoformat(), user_id, now, now),
    )
    from app.db import record_audit_event

    record_audit_event(
        db,
        user_id,
        "production.plan_created_for_order_promise",
        "production_plan",
        cursor.lastrowid,
        {
            "product_id": product_id,
            "planned_packets": planned_packets,
            "planned_for": plan_date.isoformat(),
        },
    )
    db.commit()
    return cursor.lastrowid


def cancel_production_plan(plan_id, user_id):
    try:
        plan_id = int(plan_id)
    except (TypeError, ValueError):
        raise ValueError("The production plan identifier is invalid.") from None
    db = get_db()
    plan = db.execute(
        """
        SELECT id, product_id, planned_packets, planned_for
        FROM production_plans
        WHERE id = ? AND status = 'planned'
        """,
        (plan_id,),
    ).fetchone()
    if plan is None:
        raise ValueError("That plan is already cancelled or no longer exists.")
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE production_plans SET status = 'cancelled', updated_at = ? WHERE id = ?",
        (now, plan_id),
    )
    from app.db import record_audit_event

    record_audit_event(
        db,
        user_id,
        "production.plan_cancelled",
        "production_plan",
        plan_id,
        {
            "product_id": plan["product_id"],
            "planned_packets": plan["planned_packets"],
            "planned_for": plan["planned_for"],
        },
    )
    db.commit()

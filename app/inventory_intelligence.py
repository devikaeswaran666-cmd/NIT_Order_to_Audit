import sqlite3
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from app.db import get_db, record_audit_event

MAX_SQLITE_INTEGER = 9_223_372_036_854_775_807


COUNT_ROLES = ("factory_admin", "production_supervisor")
REVIEW_ROLES = ("factory_admin", "owner")
RECEIPT_ROLES = ("factory_admin", "owner")


def _quantity(value, message, allow_zero=False):
    try:
        quantity = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message) from None
    if not quantity.is_finite() or quantity < 0 or (not allow_zero and quantity == 0):
        raise ValueError(message)
    scaled = quantity * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError("Quantities can have at most three decimal places.")
    if scaled > MAX_SQLITE_INTEGER:
        raise ValueError(message)
    return int(scaled)


def _money_paise(value, message):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message) from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(message)
    scaled = amount * 100
    if scaled > MAX_SQLITE_INTEGER:
        raise ValueError(message)
    return int(scaled.quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _whole(value, message):
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise ValueError(message) from None
    if (
        isinstance(value, bool)
        or str(parsed) != str(value).strip()
        or parsed < 0
        or parsed > MAX_SQLITE_INTEGER
    ):
        raise ValueError(message)
    return parsed


def _iso_date(value, message):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        raise ValueError(message) from None


def _stock_balance(db, stock_type, item_id):
    if stock_type == "raw_material":
        row = db.execute(
            """
            SELECT COALESCE(SUM(quantity_milliunits), 0)
            FROM material_stock_ledger WHERE raw_material_id = ?
            """,
            (item_id,),
        ).fetchone()
    else:
        row = db.execute(
            """
            SELECT COALESCE(SUM(quantity_packets), 0)
            FROM finished_goods_stock_ledger WHERE product_id = ?
            """,
            (item_id,),
        ).fetchone()
    return int(row[0])


def receive_material_lot(payload, user_id):
    if not isinstance(payload, dict):
        raise ValueError("Purchase receipt data must be an object.")
    material_id = _whole(
        payload.get("raw_material_id"),
        "Choose an active raw material.",
    )
    quantity = _quantity(
        payload.get("quantity"),
        "Enter a received quantity greater than zero.",
    )
    unit_price = _money_paise(
        payload.get("unit_price"),
        "Enter a valid non-negative unit price.",
    )
    received_date = _iso_date(
        payload.get("received_at"),
        "Enter a valid receipt date.",
    )
    expiry_date = _iso_date(
        payload.get("expires_on"),
        "Enter a valid expiry date.",
    )
    if expiry_date < received_date:
        raise ValueError("Expiry date cannot be before the receipt date.")

    supplier = str(payload.get("supplier_name", "")).strip()
    purchase_number = str(payload.get("purchase_number", "")).strip()
    lot_number = str(payload.get("lot_number", "")).strip()
    if not supplier or len(supplier) > 160:
        raise ValueError("Supplier name is required and must be 160 characters or fewer.")
    if not purchase_number or len(purchase_number) > 80:
        raise ValueError("Purchase reference is required and must be 80 characters or fewer.")
    if not lot_number or len(lot_number) > 80:
        raise ValueError("Supplier lot number is required and must be 80 characters or fewer.")

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    material = db.execute(
        "SELECT id, name FROM raw_materials WHERE id = ? AND active = 1",
        (material_id,),
    ).fetchone()
    if material is None:
        db.rollback()
        raise ValueError("That raw material is no longer active.")

    now = datetime.now(timezone.utc).isoformat()
    received_at = datetime.combine(
        received_date, datetime.min.time(), tzinfo=timezone.utc
    ).isoformat()
    try:
        purchase_id = db.execute(
            """
            INSERT INTO material_purchases (
                purchase_number, supplier_name, purchased_by, purchased_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (purchase_number, supplier, user_id, received_at),
        ).lastrowid
        item_id = db.execute(
            """
            INSERT INTO material_purchase_items (
                purchase_id, raw_material_id, quantity_milliunits, unit_price_paise
            )
            VALUES (?, ?, ?, ?)
            """,
            (purchase_id, material_id, quantity, unit_price),
        ).lastrowid
        ledger_id = db.execute(
            """
            INSERT INTO material_stock_ledger (
                raw_material_id, quantity_milliunits, source_type,
                source_id, notes, created_by, created_at
            )
            VALUES (?, ?, 'purchase', ?, ?, ?, ?)
            """,
            (
                material_id,
                quantity,
                purchase_id,
                f"Lot {lot_number} received against {purchase_number}",
                user_id,
                received_at,
            ),
        ).lastrowid
        lot_id = db.execute(
            """
            INSERT INTO material_lots (
                lot_number, raw_material_id, purchase_id, purchase_item_id,
                receipt_ledger_id, received_quantity_milliunits,
                received_at, expires_on, created_by, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lot_number,
                material_id,
                purchase_id,
                item_id,
                ledger_id,
                quantity,
                received_at,
                expiry_date.isoformat(),
                user_id,
                now,
            ),
        ).lastrowid
        db.execute(
            "UPDATE raw_materials SET purchase_price_paise = ? WHERE id = ?",
            (unit_price, material_id),
        )
        record_audit_event(
            db,
            user_id,
            "inventory.material_lot_received",
            "material_lot",
            lot_id,
            {
                "lot_number": lot_number,
                "purchase_number": purchase_number,
                "raw_material_id": material_id,
                "quantity_milliunits": quantity,
                "unit_price_paise": unit_price,
                "expires_on": expiry_date.isoformat(),
            },
        )
        db.commit()
        return lot_id
    except (sqlite3.Error, ValueError):
        db.rollback()
        raise


def allocate_from_expiring_lots(db, material_id, quantity, run_id, user_id, issued_at):
    """Allocate consumption to eligible lots first; historical stock stays untracked."""
    balance = _stock_balance(db, "raw_material", material_id)
    lots = db.execute(
        """
        SELECT l.id, l.received_quantity_milliunits, l.expires_on,
               COALESCE((
                   SELECT SUM(i.quantity_milliunits)
                   FROM material_lot_issues i WHERE i.lot_id = l.id
               ), 0) AS issued_milliunits,
               COALESCE((
                   SELECT SUM(a.quantity_milliunits)
                   FROM material_lot_adjustments a WHERE a.lot_id = l.id
               ), 0) AS adjusted_milliunits
        FROM material_lots l
        WHERE l.raw_material_id = ?
        ORDER BY l.expires_on, l.received_at, l.id
        """,
        (material_id,),
    ).fetchall()
    tracked_remaining = sum(
        int(lot["received_quantity_milliunits"])
        - int(lot["issued_milliunits"])
        + int(lot["adjusted_milliunits"])
        for lot in lots
    )
    untracked_balance = balance - tracked_remaining
    if untracked_balance < 0:
        raise ValueError(
            "Tracked lot balances exceed the material ledger. Reconcile inventory before production."
        )

    remaining = quantity
    today = date.today().isoformat()
    for lot in lots:
        if lot["expires_on"] < today:
            continue
        lot_remaining = (
            int(lot["received_quantity_milliunits"])
            - int(lot["issued_milliunits"])
            + int(lot["adjusted_milliunits"])
        )
        allocated = min(remaining, lot_remaining)
        if allocated:
            db.execute(
                """
                INSERT INTO material_lot_issues (
                    lot_id, production_run_id, quantity_milliunits, issued_at
                )
                VALUES (?, ?, ?, ?)
                """,
                (lot["id"], run_id, allocated, issued_at),
            )
            remaining -= allocated
        if remaining == 0:
            return

    if remaining > untracked_balance:
        raise ValueError(
            "Available non-expired lots and untracked stock are insufficient for this consumption."
        )


def create_stock_count(payload, user_id):
    if not isinstance(payload, dict):
        raise ValueError("Stock count data must be an object.")
    stock_type = str(payload.get("stock_type", ""))
    if stock_type not in ("raw_material", "finished_good"):
        raise ValueError("Choose raw material or finished goods.")
    item_id = _whole(payload.get("item_id"), "Choose an inventory item.")
    if stock_type == "raw_material":
        quantity = _quantity(
            payload.get("quantity"),
            "Enter a physical quantity of zero or more.",
            allow_zero=True,
        )
        item = "raw_materials"
    else:
        quantity = _whole(
            payload.get("quantity"),
            "Enter a whole-packet physical quantity of zero or more.",
        )
        item = "products"

    notes = str(payload.get("notes", "")).strip()
    if len(notes) > 500:
        raise ValueError("Count notes must be 500 characters or fewer.")
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        f"SELECT id FROM {item} WHERE id = ? AND active = 1", (item_id,)
    ).fetchone()
    if row is None:
        db.rollback()
        raise ValueError("That inventory item is no longer active.")
    ledger_quantity = _stock_balance(db, stock_type, item_id)
    now = datetime.now(timezone.utc).isoformat()
    difference = quantity - ledger_quantity
    count_id = db.execute(
        """
        INSERT INTO stock_reconciliations (
            stock_type, item_id, ledger_quantity, counted_quantity,
            difference, notes, counted_by, counted_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            stock_type,
            item_id,
            ledger_quantity,
            quantity,
            difference,
            notes,
            user_id,
            now,
        ),
    ).lastrowid
    record_audit_event(
        db,
        user_id,
        "inventory.stock_count_recorded",
        "stock_reconciliation",
        count_id,
        {
            "stock_type": stock_type,
            "item_id": item_id,
            "ledger_quantity": ledger_quantity,
            "counted_quantity": quantity,
            "difference": difference,
        },
    )
    db.commit()
    return count_id


def review_stock_count(count_id, reviewer_id):
    count_id = _whole(count_id, "The stock count is invalid.")
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    count = db.execute(
        """
        SELECT id, stock_type, item_id, ledger_quantity, counted_quantity,
               counted_by, status
        FROM stock_reconciliations WHERE id = ?
        """,
        (count_id,),
    ).fetchone()
    if count is None or count["status"] != "pending":
        db.rollback()
        raise ValueError("Only a pending stock count can be reviewed.")
    if int(count["counted_by"]) == int(reviewer_id):
        db.rollback()
        raise ValueError("A different authorized user must review this stock count.")
    current_quantity = _stock_balance(db, count["stock_type"], count["item_id"])
    if current_quantity != int(count["ledger_quantity"]):
        db.rollback()
        raise ValueError("Stock changed after this count. Record a fresh physical count.")

    difference = int(count["counted_quantity"]) - current_quantity
    now = datetime.now(timezone.utc).isoformat()
    status = "confirmed" if difference == 0 else "adjusted"
    try:
        if difference:
            if count["stock_type"] == "raw_material":
                if difference < 0:
                    lots = db.execute(
                        """
                        SELECT l.id, l.received_quantity_milliunits,
                               COALESCE((
                                   SELECT SUM(i.quantity_milliunits)
                                   FROM material_lot_issues i WHERE i.lot_id = l.id
                               ), 0) AS issued_milliunits,
                               COALESCE((
                                   SELECT SUM(a.quantity_milliunits)
                                   FROM material_lot_adjustments a WHERE a.lot_id = l.id
                               ), 0) AS adjusted_milliunits
                        FROM material_lots l
                        WHERE l.raw_material_id = ?
                        ORDER BY l.expires_on, l.received_at, l.id
                        """,
                        (count["item_id"],),
                    ).fetchall()
                    to_remove = -difference
                    for lot in lots:
                        remaining_lot = (
                            int(lot["received_quantity_milliunits"])
                            - int(lot["issued_milliunits"])
                            + int(lot["adjusted_milliunits"])
                        )
                        removed = min(to_remove, remaining_lot)
                        if removed:
                            db.execute(
                                """
                                INSERT INTO material_lot_adjustments (
                                    lot_id, reconciliation_id, quantity_milliunits,
                                    created_by, created_at
                                )
                                VALUES (?, ?, ?, ?, ?)
                                """,
                                (
                                    lot["id"],
                                    count_id,
                                    -removed,
                                    reviewer_id,
                                    now,
                                ),
                            )
                            to_remove -= removed
                        if not to_remove:
                            break
                db.execute(
                    """
                    INSERT INTO material_stock_ledger (
                        raw_material_id, quantity_milliunits, source_type,
                        source_id, notes, created_by, created_at
                    )
                    VALUES (?, ?, 'adjustment', ?, ?, ?, ?)
                    """,
                    (
                        count["item_id"],
                        difference,
                        count_id,
                        f"Approved physical count #{count_id}",
                        reviewer_id,
                        now,
                    ),
                )
            else:
                db.execute(
                    """
                    INSERT INTO finished_goods_stock_ledger (
                        product_id, quantity_packets, source_type,
                        source_id, notes, created_by, created_at
                    )
                    VALUES (?, ?, 'adjustment', ?, ?, ?, ?)
                    """,
                    (
                        count["item_id"],
                        difference,
                        count_id,
                        f"Approved physical count #{count_id}",
                        reviewer_id,
                        now,
                    ),
                )
        db.execute(
            """
            UPDATE stock_reconciliations
            SET difference = ?, status = ?, reviewed_by = ?, reviewed_at = ?
            WHERE id = ?
            """,
            (difference, status, reviewer_id, now, count_id),
        )
        record_audit_event(
            db,
            reviewer_id,
            "inventory.stock_count_reviewed",
            "stock_reconciliation",
            count_id,
            {
                "stock_type": count["stock_type"],
                "item_id": int(count["item_id"]),
                "difference": difference,
                "status": status,
            },
        )
        db.commit()
        return status
    except (sqlite3.Error, ValueError):
        db.rollback()
        raise


def _flow_events(db):
    return [
        dict(row)
        for row in db.execute(
            """
            SELECT * FROM (
                SELECT 'raw_material' AS stock_type,
                       m.name AS item_name, m.unit,
                       l.quantity_milliunits AS quantity,
                       l.source_type, l.notes, l.created_at,
                       COALESCE(u.display_name, 'System') AS actor
                FROM material_stock_ledger l
                JOIN raw_materials m ON m.id = l.raw_material_id
                LEFT JOIN users u ON u.id = l.created_by
                UNION ALL
                SELECT 'finished_good' AS stock_type,
                       p.name AS item_name, 'packets' AS unit,
                       l.quantity_packets AS quantity,
                       l.source_type, l.notes, l.created_at,
                       COALESCE(u.display_name, 'System') AS actor
                FROM finished_goods_stock_ledger l
                JOIN products p ON p.id = l.product_id
                LEFT JOIN users u ON u.id = l.created_by
            )
            ORDER BY created_at DESC
            LIMIT 100
            """
        ).fetchall()
    ]


def _reconciliation_rows(db):
    return [
        dict(row)
        for row in db.execute(
            """
            SELECT r.id, r.stock_type, r.item_id, r.ledger_quantity,
                   r.counted_quantity, r.difference, r.status, r.notes,
                   r.counted_at, r.reviewed_at,
                   counter.display_name AS counted_by_name,
                   reviewer.display_name AS reviewed_by_name,
                   CASE WHEN r.stock_type = 'raw_material' THEN m.name
                        ELSE p.name END AS item_name,
                   CASE WHEN r.stock_type = 'raw_material' THEN m.unit
                        ELSE 'packets' END AS unit
            FROM stock_reconciliations r
            LEFT JOIN raw_materials m
              ON r.stock_type = 'raw_material' AND m.id = r.item_id
            LEFT JOIN products p
              ON r.stock_type = 'finished_good' AND p.id = r.item_id
            JOIN users counter ON counter.id = r.counted_by
            LEFT JOIN users reviewer ON reviewer.id = r.reviewed_by
            ORDER BY r.counted_at DESC, r.id DESC
            LIMIT 100
            """
        ).fetchall()
    ]


def _recall_traces(db):
    traces = {}
    rows = db.execute(
        """
        SELECT l.id AS lot_id, l.lot_number, l.expires_on,
               m.name AS material_name, m.unit,
               i.quantity_milliunits, r.id AS run_id, r.run_number,
               r.produced_at, r.actual_good_packets,
               p.id AS product_id, p.name AS product_name
        FROM material_lots l
        JOIN raw_materials m ON m.id = l.raw_material_id
        JOIN material_lot_issues i ON i.lot_id = l.id
        JOIN production_runs r ON r.id = i.production_run_id
        JOIN products p ON p.id = r.product_id
        ORDER BY l.expires_on, r.produced_at, r.id
        """
    ).fetchall()
    for row in rows:
        key = int(row["lot_id"])
        if key not in traces:
            traces[key] = {
                "lot_number": row["lot_number"],
                "expires_on": row["expires_on"],
                "material_name": row["material_name"],
                "unit": row["unit"],
                "batches": [],
            }
        dispatches = db.execute(
            """
            SELECT DISTINCT d.id AS dispatch_id, o.order_number,
                   c.name AS customer_name, d.quantity_packets,
                   d.dispatched_at,
                   (SELECT COUNT(*) FROM order_items oi2
                    WHERE oi2.order_id = o.id) AS product_line_count
            FROM dispatches d
            JOIN orders o ON o.id = d.order_id
            JOIN customers c ON c.id = o.customer_id
            JOIN order_items oi ON oi.order_id = o.id
            WHERE oi.product_id = ? AND d.dispatched_at >= ?
            ORDER BY d.dispatched_at
            """,
            (row["product_id"], row["produced_at"]),
        ).fetchall()
        balance = _stock_balance(db, "finished_good", int(row["product_id"]))
        traces[key]["batches"].append(
            {
                "run_number": row["run_number"],
                "produced_at": row["produced_at"],
                "product_name": row["product_name"],
                "lot_quantity_milliunits": int(row["quantity_milliunits"]),
                "good_packets": int(row["actual_good_packets"]),
                "current_product_balance_packets": balance,
                "customers": [
                    {
                        "order_number": item["order_number"],
                        "customer_name": item["customer_name"],
                        "dispatched_at": item["dispatched_at"],
                        "dispatched_packets": (
                            int(item["quantity_packets"])
                            if int(item["product_line_count"]) == 1
                            else None
                        ),
                        "dispatch_quantity_ambiguous": (
                            int(item["product_line_count"]) > 1
                        ),
                    }
                    for item in dispatches
                ],
            }
        )
    return list(traces.values())


def get_inventory_workspace():
    db = get_db()
    materials = [
        dict(row)
        for row in db.execute(
            """
            SELECT m.id, m.name, m.sku, m.unit,
                   COALESCE(SUM(l.quantity_milliunits), 0) AS balance_milliunits,
                   COALESCE((
                       SELECT SUM(ml.received_quantity_milliunits)
                       FROM material_lots ml
                       WHERE ml.raw_material_id = m.id
                   ), 0) AS tracked_receipts_milliunits
            FROM raw_materials m
            LEFT JOIN material_stock_ledger l ON l.raw_material_id = m.id
            WHERE m.active = 1
            GROUP BY m.id
            ORDER BY m.name
            """
        ).fetchall()
    ]
    products = [
        dict(row)
        for row in db.execute(
            """
            SELECT p.id, p.name, p.sku,
                   COALESCE(SUM(l.quantity_packets), 0) AS balance_packets
            FROM products p
            LEFT JOIN finished_goods_stock_ledger l ON l.product_id = p.id
            WHERE p.active = 1
            GROUP BY p.id
            ORDER BY p.name
            """
        ).fetchall()
    ]
    lots = [
        dict(row)
        for row in db.execute(
            """
            SELECT l.id, l.lot_number, l.raw_material_id, m.name AS material_name,
                   m.unit, l.received_quantity_milliunits, l.received_at,
                   l.expires_on, p.purchase_number, p.supplier_name,
                   l.received_quantity_milliunits -
                       COALESCE((
                           SELECT SUM(i.quantity_milliunits)
                           FROM material_lot_issues i WHERE i.lot_id = l.id
                       ), 0) +
                       COALESCE((
                           SELECT SUM(a.quantity_milliunits)
                           FROM material_lot_adjustments a WHERE a.lot_id = l.id
                       ), 0) AS remaining_milliunits
            FROM material_lots l
            JOIN raw_materials m ON m.id = l.raw_material_id
            JOIN material_purchases p ON p.id = l.purchase_id
            GROUP BY l.id
            HAVING remaining_milliunits > 0
            ORDER BY l.expires_on, l.received_at
            """
        ).fetchall()
    ]
    today = date.today().isoformat()
    for lot in lots:
        days = (date.fromisoformat(lot["expires_on"]) - date.today()).days
        lot["days_to_expiry"] = days
        lot["expiry_status"] = (
            "expired" if days < 0 else "expiring_soon" if days <= 30 else "eligible"
        )

    return {
        "materials": materials,
        "products": products,
        "lots": lots,
        "today": today,
        "eligible_issue_order": [
            lot for lot in lots if lot["expires_on"] >= today
        ],
        "flow": _flow_events(db),
        "reconciliations": _reconciliation_rows(db),
        "recall_traces": _recall_traces(db),
    }

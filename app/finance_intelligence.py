import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from flask import current_app

from app.db import get_db


OVERDUE_DAYS = 30
HIGH_BALANCE_PAISE = 1_000_000
WATCH_BALANCE_PAISE = 250_000


def _money(paise):
    return f"₹{Decimal(int(paise or 0)) / Decimal(100):,.2f}"


def _format_quantity(milliunits, unit):
    value = f"{Decimal(int(milliunits or 0)) / Decimal(1000):,.3f}"
    return f"{value.rstrip('0').rstrip('.')} {unit}"


def _gst(taxable, basis_points, interstate):
    total = (int(taxable) * int(basis_points) + 5000) // 10000
    if interstate:
        return 0, 0, total
    cgst = total // 2
    return cgst, total - cgst, 0


def _cost_dna(db):
    rows = db.execute(
        """
        WITH recent_runs AS (
            SELECT id, run_number, product_id, actual_good_packets,
                   labour_cost_paise, utilities_cost_paise, produced_at
            FROM production_runs
            ORDER BY produced_at DESC, id DESC
            LIMIT 500
        )
        SELECT r.id, r.run_number, r.actual_good_packets,
               r.labour_cost_paise, r.utilities_cost_paise,
               r.produced_at, p.name AS product_name,
               c.raw_material_id, m.name AS material_name, m.unit,
               c.actual_quantity_milliunits, c.unit_cost_paise
        FROM recent_runs r
        JOIN products p ON p.id = r.product_id
        LEFT JOIN production_consumption c ON c.production_run_id = r.id
        LEFT JOIN raw_materials m ON m.id = c.raw_material_id
        ORDER BY r.produced_at DESC, r.id DESC
        LIMIT 500
        """
    ).fetchall()
    by_run = {}
    for row in rows:
        run = by_run.setdefault(
            int(row["id"]),
            {
                "run_number": row["run_number"],
                "product_name": row["product_name"],
                "produced_at": row["produced_at"],
                "good_packets": int(row["actual_good_packets"]),
                "labour_cost_paise": int(row["labour_cost_paise"]),
                "utilities_cost_paise": int(row["utilities_cost_paise"]),
                "material_cost_paise": 0,
                "ingredient_cost_paise": 0,
                "packaging_cost_paise": 0,
                "materials": [],
            },
        )
        if row["raw_material_id"] is None:
            continue
        material_cost = (
            int(row["actual_quantity_milliunits"]) * int(row["unit_cost_paise"])
            + 500
        ) // 1000
        run["material_cost_paise"] += material_cost
        packaging = any(
            term in row["material_name"].casefold()
            for term in ("pouch", "pack", "carton", "label", "box", "wrapper")
        )
        bucket = "packaging_cost_paise" if packaging else "ingredient_cost_paise"
        run[bucket] += material_cost
        run["materials"].append(
            {
                "name": row["material_name"],
                "quantity": _format_quantity(
                    row["actual_quantity_milliunits"], row["unit"]
                ),
                "cost_paise": material_cost,
                "classification": "packaging" if packaging else "ingredient / material",
            }
        )

    product_totals = {}
    run_summaries = []
    for run in by_run.values():
        total = (
            run["material_cost_paise"]
            + run["labour_cost_paise"]
            + run["utilities_cost_paise"]
        )
        run["total_cost_paise"] = total
        run["cost_per_good_packet_paise"] = (
            (total + run["good_packets"] // 2) // run["good_packets"]
            if run["good_packets"]
            else None
        )
        run["overhead_recording_status"] = "No separate overhead records in the schema"
        aggregate = product_totals.setdefault(
            run["product_name"],
            {
                "good_packets": 0,
                "total_cost_paise": 0,
                "material_cost_paise": 0,
                "ingredient_cost_paise": 0,
                "packaging_cost_paise": 0,
                "labour_cost_paise": 0,
                "utilities_cost_paise": 0,
                "batch_count": 0,
            },
        )
        for key in (
            "good_packets",
            "total_cost_paise",
            "material_cost_paise",
            "ingredient_cost_paise",
            "packaging_cost_paise",
            "labour_cost_paise",
            "utilities_cost_paise",
        ):
            aggregate[key] += run[key]
        aggregate["batch_count"] += 1
        run_summaries.append(run)

    summary = []
    for product, aggregate in product_totals.items():
        denominator = aggregate["good_packets"]
        aggregate["product_name"] = product
        aggregate["cost_per_good_packet_paise"] = (
            (aggregate["total_cost_paise"] + denominator // 2) // denominator
            if denominator
            else None
        )
        aggregate["overhead_cost_paise"] = None
        summary.append(aggregate)
    return {"products": summary, "runs": run_summaries[:100]}


def _credit_risk(db):
    rows = db.execute(
        """
        SELECT c.id, c.name, c.state,
               i.id AS invoice_id, i.invoice_number, i.total_paise, i.issued_at,
               COALESCE(paid.total_paise, 0) AS paid_paise
        FROM customers c
        LEFT JOIN orders o ON o.customer_id = c.id
        LEFT JOIN invoices i ON i.order_id = o.id
        LEFT JOIN (
            SELECT order_id, SUM(amount_paise) AS total_paise
            FROM payments GROUP BY order_id
        ) paid ON paid.order_id = o.id
        ORDER BY c.name, i.issued_at
        """
    ).fetchall()
    customers = {}
    today = date.today()
    for row in rows:
        customer = customers.setdefault(
            int(row["id"]),
            {
                "id": int(row["id"]),
                "name": row["name"],
                "state": row["state"],
                "outstanding_paise": 0,
                "overdue_paise": 0,
                "oldest_unpaid_days": 0,
                "invoice_count": 0,
                "reasons": [],
            },
        )
        if row["invoice_id"] is None:
            continue
        invoice_due = max(0, int(row["total_paise"]) - int(row["paid_paise"]))
        if invoice_due == 0:
            continue
        customer["invoice_count"] += 1
        customer["outstanding_paise"] += invoice_due
        try:
            issued_date = date.fromisoformat(str(row["issued_at"])[:10])
            age_days = max(0, (today - issued_date).days)
        except ValueError:
            age_days = 0
        if age_days > customer["oldest_unpaid_days"]:
            customer["oldest_unpaid_days"] = age_days
        if age_days > OVERDUE_DAYS:
            customer["overdue_paise"] += invoice_due

    for customer in customers.values():
        if customer["overdue_paise"]:
            customer["risk"] = "high"
            customer["reasons"].append(f"Overdue more than {OVERDUE_DAYS} days")
        elif customer["outstanding_paise"] >= HIGH_BALANCE_PAISE:
            customer["risk"] = "high"
            customer["reasons"].append("Outstanding balance exceeds ₹10,000")
        elif customer["outstanding_paise"] >= WATCH_BALANCE_PAISE:
            customer["risk"] = "watch"
            customer["reasons"].append("Outstanding balance is ₹2,500 or more")
        elif customer["outstanding_paise"]:
            customer["risk"] = "watch"
            customer["reasons"].append("Open invoice balance")
        else:
            customer["risk"] = "clear"
            customer["reasons"].append("No unpaid invoiced balance")
    return sorted(
        customers.values(),
        key=lambda item: (-item["overdue_paise"], -item["outstanding_paise"], item["name"]),
    )


def _invoice_differences(db, updated_from=None, updated_before=None):
    date_filter = ""
    date_parameters = []
    if updated_from is not None and updated_before is not None:
        date_filter = "WHERE o.updated_at >= ? AND o.updated_at < ?"
        date_parameters = [updated_from, updated_before]
    orders = db.execute(
        f"""
        SELECT o.id, o.order_number, o.status, o.created_at, o.updated_at,
               c.name AS customer_name, c.state AS customer_state,
               i.id AS invoice_id, i.invoice_number, i.taxable_amount_paise,
               i.cgst_paise, i.sgst_paise, i.igst_paise, i.total_paise,
               i.issued_at,
               COALESCE(lines.quantity_packets, 0) AS ordered_packets,
               COALESCE(lines.taxable_paise, 0) AS expected_taxable_paise,
               COALESCE(lines.cgst_paise, 0) AS expected_cgst_paise,
               COALESCE(lines.sgst_paise, 0) AS expected_sgst_paise,
               COALESCE(lines.igst_paise, 0) AS expected_igst_paise,
               COALESCE(dispatched.quantity_packets, 0) AS dispatched_packets,
               COALESCE(paid.amount_paise, 0) AS paid_paise
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        LEFT JOIN invoices i ON i.order_id = o.id
        LEFT JOIN (
            SELECT oi.order_id,
                   SUM(oi.quantity_packets) AS quantity_packets,
                   SUM(oi.quantity_packets * oi.unit_price_paise) AS taxable_paise,
                   SUM(CASE WHEN lower(c.state) = lower(?)
                       THEN ((oi.quantity_packets * oi.unit_price_paise * oi.gst_rate_basis_points + 5000) / 10000) / 2
                       ELSE 0 END) AS cgst_paise,
                   SUM(CASE WHEN lower(c.state) = lower(?)
                       THEN ((oi.quantity_packets * oi.unit_price_paise * oi.gst_rate_basis_points + 5000) / 10000) -
                            (((oi.quantity_packets * oi.unit_price_paise * oi.gst_rate_basis_points + 5000) / 10000) / 2)
                       ELSE 0 END) AS sgst_paise,
                   SUM(CASE WHEN lower(c.state) != lower(?)
                       THEN (oi.quantity_packets * oi.unit_price_paise * oi.gst_rate_basis_points + 5000) / 10000
                       ELSE 0 END) AS igst_paise
            FROM order_items oi
            JOIN orders o2 ON o2.id = oi.order_id
            JOIN customers c ON c.id = o2.customer_id
            GROUP BY oi.order_id
        ) lines ON lines.order_id = o.id
        LEFT JOIN (
            SELECT order_id, SUM(quantity_packets) AS quantity_packets
            FROM dispatches GROUP BY order_id
        ) dispatched ON dispatched.order_id = o.id
        LEFT JOIN (
            SELECT order_id, SUM(amount_paise) AS amount_paise
            FROM payments GROUP BY order_id
        ) paid ON paid.order_id = o.id
        {date_filter}
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT 250
        """,
        (
            current_app.config.get("GST_STATE", "Tamil Nadu"),
            current_app.config.get("GST_STATE", "Tamil Nadu"),
            current_app.config.get("GST_STATE", "Tamil Nadu"),
            *date_parameters,
        ),
    ).fetchall()
    results = []
    for row in orders:
        issues = []
        invoice_total = int(row["total_paise"] or 0)
        invoice_taxable = int(row["taxable_amount_paise"] or 0)
        tax_components = sum(
            int(row[key] or 0) for key in ("cgst_paise", "sgst_paise", "igst_paise")
        )
        if row["invoice_id"] is None and row["status"] in (
            "invoiced",
            "partially_dispatched",
            "dispatched",
        ):
            issues.append("Order status indicates invoicing, but no invoice record exists")
        if row["invoice_id"] is not None:
            expected_total = (
                int(row["expected_taxable_paise"])
                + int(row["expected_cgst_paise"])
                + int(row["expected_sgst_paise"])
                + int(row["expected_igst_paise"])
            )
            if invoice_taxable != int(row["expected_taxable_paise"]):
                issues.append("Invoice taxable value differs from order lines")
            if (
                int(row["cgst_paise"]) != int(row["expected_cgst_paise"])
                or int(row["sgst_paise"]) != int(row["expected_sgst_paise"])
                or int(row["igst_paise"]) != int(row["expected_igst_paise"])
            ):
                issues.append("GST split or amount differs from customer state and order lines")
            if invoice_total != invoice_taxable + tax_components:
                issues.append("Invoice total does not equal taxable amount plus GST")
            if invoice_total != expected_total:
                issues.append("Invoice total differs from recomputed order-line total")
        if row["dispatched_packets"] > row["ordered_packets"]:
            issues.append("Dispatch quantity exceeds ordered quantity")
        if row["status"] == "dispatched" and row["dispatched_packets"] < row["ordered_packets"]:
            issues.append("Order is marked dispatched but dispatch records are short")
        if int(row["paid_paise"]) > invoice_total and row["invoice_id"] is not None:
            issues.append("Recorded payments exceed invoice total")
        results.append(
            {
                "order_id": int(row["id"]),
                "order_number": row["order_number"],
                "customer_name": row["customer_name"],
                "status": row["status"],
                "invoice_number": row["invoice_number"],
                "ordered_packets": int(row["ordered_packets"]),
                "dispatched_packets": int(row["dispatched_packets"]),
                "invoice_total_paise": invoice_total if row["invoice_id"] else None,
                "expected_total_paise": (
                    int(row["expected_taxable_paise"])
                    + int(row["expected_cgst_paise"])
                    + int(row["expected_sgst_paise"])
                    + int(row["expected_igst_paise"])
                ),
                "paid_paise": int(row["paid_paise"]),
                "issues": issues,
                "status_label": "Needs review" if issues else "Consistent",
            }
        )
    return results


def _order_catalog(db):
    return [
        dict(row)
        for row in db.execute(
            """
            SELECT o.id, o.order_number, c.name AS customer_name, o.status,
                   o.created_at, o.updated_at
            FROM orders o JOIN customers c ON c.id = o.customer_id
            ORDER BY o.created_at DESC, o.id DESC LIMIT 200
            """
        ).fetchall()
    ]


def _order_evidence(db, order_id):
    order = db.execute(
        """
        SELECT o.*, c.name AS customer_name, c.state, u.display_name AS salesman
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        JOIN users u ON u.id = o.salesman_id
        WHERE o.id = ?
        """,
        (order_id,),
    ).fetchone()
    if order is None:
        return None
    evidence = [
        {
            "kind": "Sales order",
            "reference": order["order_number"],
            "when": order["created_at"],
            "detail": f"{order['customer_name']} · {order['status'].replace('_', ' ').title()} · created by {order['salesman']}",
        }
    ]
    product_ids = set()
    for row in db.execute(
        "SELECT product_id, quantity_packets, unit_price_paise, gst_rate_basis_points FROM order_items WHERE order_id = ? ORDER BY id",
        (order_id,),
    ).fetchall():
        product_ids.add(int(row["product_id"]))
        product = db.execute(
            "SELECT name FROM products WHERE id = ?", (row["product_id"],)
        ).fetchone()
        evidence.append(
            {
                "kind": "Order line",
                "reference": product["name"] if product else str(row["product_id"]),
                "when": order["created_at"],
                "detail": f"{row['quantity_packets']} packets · {_money(row['unit_price_paise'])} each · GST {row['gst_rate_basis_points'] / 100:.2f}%",
            }
        )
    if product_ids:
        placeholders = ",".join("?" for _ in product_ids)
        candidate_runs = db.execute(
            f"""
            SELECT r.id, r.run_number, r.actual_good_packets, r.produced_at,
                   p.name AS product_name
            FROM production_runs r
            JOIN products p ON p.id = r.product_id
            WHERE r.product_id IN ({placeholders})
            ORDER BY r.produced_at, r.id
            LIMIT 50
            """,
            tuple(sorted(product_ids)),
        ).fetchall()
        for run in candidate_runs:
            evidence.append(
                {
                    "kind": "Related production batch",
                    "reference": run["run_number"],
                    "when": run["produced_at"],
                    "detail": (
                        f"{run['product_name']} · {run['actual_good_packets']} good packets. "
                        "Same-product candidate only; the database does not allocate batches to orders."
                    ),
                }
            )
            lots = db.execute(
                """
                SELECT l.lot_number, l.expires_on, i.quantity_milliunits,
                       m.name AS material_name, m.unit,
                       p.purchase_number, p.supplier_name, p.purchased_at
                FROM material_lot_issues i
                JOIN material_lots l ON l.id = i.lot_id
                JOIN raw_materials m ON m.id = l.raw_material_id
                JOIN material_purchases p ON p.id = l.purchase_id
                WHERE i.production_run_id = ?
                ORDER BY l.expires_on, l.lot_number
                """,
                (run["id"],),
            ).fetchall()
            for lot in lots:
                evidence.append(
                    {
                        "kind": "Tracked lot / purchase evidence",
                        "reference": f"{lot['lot_number']} · {lot['purchase_number']}",
                        "when": lot["purchased_at"],
                        "detail": (
                            f"{lot['supplier_name']} · {lot['material_name']} "
                            f"{_format_quantity(lot['quantity_milliunits'], lot['unit'])} "
                            f"issued to {run['run_number']} · expires {lot['expires_on']}. "
                            "Purchase-to-order link is indirect through the candidate batch."
                        ),
                    }
                )
    invoice = db.execute(
        """
        SELECT i.*, u.display_name AS issued_by_name
        FROM invoices i JOIN users u ON u.id = i.issued_by
        WHERE i.order_id = ?
        """,
        (order_id,),
    ).fetchone()
    if invoice:
        evidence.append(
            {
                "kind": "GST invoice",
                "reference": invoice["invoice_number"],
                "when": invoice["issued_at"],
                "detail": f"Total {_money(invoice['total_paise'])} · CGST {_money(invoice['cgst_paise'])} · SGST {_money(invoice['sgst_paise'])} · IGST {_money(invoice['igst_paise'])} · issued by {invoice['issued_by_name']}",
            }
        )
    for dispatch in db.execute(
        """
        SELECT d.id, d.quantity_packets, d.dispatched_at,
               u.display_name AS dispatched_by_name
        FROM dispatches d JOIN users u ON u.id = d.dispatched_by
        WHERE d.order_id = ? ORDER BY d.dispatched_at, d.id
        """,
        (order_id,),
    ).fetchall():
        evidence.append(
            {
                "kind": "Dispatch",
                "reference": f"Dispatch #{dispatch['id']}",
                "when": dispatch["dispatched_at"],
                "detail": f"{dispatch['quantity_packets']} packets · recorded by {dispatch['dispatched_by_name']}",
            }
        )
    for payment in db.execute(
        """
        SELECT p.id, p.amount_paise, p.reference, p.received_at,
               u.display_name AS received_by_name
        FROM payments p JOIN users u ON u.id = p.received_by
        WHERE p.order_id = ? ORDER BY p.received_at, p.id
        """,
        (order_id,),
    ).fetchall():
        evidence.append(
            {
                "kind": "Payment",
                "reference": payment["reference"] or f"Payment #{payment['id']}",
                "when": payment["received_at"],
                "detail": f"{_money(payment['amount_paise'])} · received by {payment['received_by_name']}",
            }
        )
    audit_rows = db.execute(
        """
        SELECT e.action, e.entity_type, e.entity_id, e.details_json, e.created_at,
               COALESCE(u.display_name, 'System') AS actor
        FROM audit_events e
        LEFT JOIN users u ON u.id = e.user_id
        WHERE e.entity_type = 'order' AND e.entity_id = ?
        ORDER BY e.created_at, e.id
        """,
        (str(order_id),),
    ).fetchall()
    for event in audit_rows:
        try:
            details = json.loads(event["details_json"])
        except (TypeError, json.JSONDecodeError):
            details = {}
        evidence.append(
            {
                "kind": "Audit event",
                "reference": event["action"],
                "when": event["created_at"],
                "detail": f"{event['actor']} · {json.dumps(details, ensure_ascii=False, sort_keys=True)}",
            }
        )
    return sorted(evidence, key=lambda event: (event["when"], event["kind"]))


def _journey(db, order_id):
    evidence = _order_evidence(db, order_id)
    if evidence is None:
        return None
    return {
        "order": next(item for item in evidence if item["kind"] == "Sales order"),
        "events": evidence,
        "milestones_note": (
            "Only persisted event timestamps are shown. Verification, approval, "
            "and auditor-report milestones are not fabricated when no event is stored."
        ),
    }


def _readiness(db, today=None):
    today = today or date.today()
    month_start = today.replace(day=1).isoformat()
    month_end = (today + timedelta(days=1)).isoformat()
    issues = []
    checks = []

    no_invoice = db.execute(
        """
        SELECT COUNT(*) FROM orders o
        LEFT JOIN invoices i ON i.order_id = o.id
        WHERE o.updated_at >= ? AND o.updated_at < ?
          AND o.status IN ('invoiced', 'partially_dispatched', 'dispatched')
          AND i.id IS NULL
        """,
        (month_start, month_end),
    ).fetchone()[0]
    checks.append({"label": "Invoiced/dispatch status has invoice", "issues": int(no_invoice)})
    if no_invoice:
        issues.append(f"{no_invoice} invoiced or dispatched order(s) have no invoice record")

    inconsistent = sum(
        1
        for item in _invoice_differences(db, month_start, month_end)
        if item["issues"]
    )
    checks.append({"label": "Invoice, tax, dispatch, payment consistency", "issues": inconsistent})
    if inconsistent:
        issues.append(f"{inconsistent} order(s) have invoice, tax, dispatch, or payment differences")

    overdue_cutoff = (today - timedelta(days=OVERDUE_DAYS)).isoformat()
    overdue = db.execute(
        """
        SELECT COUNT(DISTINCT i.id)
        FROM invoices i
        JOIN orders o ON o.id = i.order_id
        LEFT JOIN (
            SELECT order_id, SUM(amount_paise) AS amount_paise
            FROM payments GROUP BY order_id
        ) paid ON paid.order_id = i.order_id
        WHERE i.issued_at < ?
          AND i.total_paise > COALESCE(paid.amount_paise, 0)
        """,
        (overdue_cutoff,),
    ).fetchone()[0]
    checks.append({"label": f"Customer invoices over {OVERDUE_DAYS} days", "issues": int(overdue)})
    if overdue:
        issues.append(f"{overdue} unpaid invoice(s) are older than {OVERDUE_DAYS} days")

    pending_counts = db.execute(
        "SELECT COUNT(*) FROM stock_reconciliations WHERE status = 'pending'"
    ).fetchone()[0]
    checks.append({"label": "Stock counts independently reviewed", "issues": int(pending_counts)})
    if pending_counts:
        issues.append(f"{pending_counts} physical stock count(s) await independent review")

    negative = db.execute(
        """
        SELECT
            (SELECT COUNT(*) FROM (
                SELECT raw_material_id FROM material_stock_ledger
                GROUP BY raw_material_id HAVING SUM(quantity_milliunits) < 0
            )) +
            (SELECT COUNT(*) FROM (
                SELECT product_id FROM finished_goods_stock_ledger
                GROUP BY product_id HAVING SUM(quantity_packets) < 0
            ))
        """
    ).fetchone()[0]
    checks.append({"label": "Ledger balances are non-negative", "issues": int(negative)})
    if negative:
        issues.append(f"{negative} stock ledger balance(s) are negative")

    missing_purchase_lines = db.execute(
        """
        SELECT COUNT(*) FROM material_purchases p
        LEFT JOIN material_purchase_items i ON i.purchase_id = p.id
        WHERE p.purchased_at >= ? AND p.purchased_at < ? AND i.id IS NULL
        """,
        (month_start, month_end),
    ).fetchone()[0]
    checks.append({"label": "Purchases have item evidence", "issues": int(missing_purchase_lines)})
    if missing_purchase_lines:
        issues.append(f"{missing_purchase_lines} purchase record(s) have no item lines")

    evidence_gaps = db.execute(
        """
        SELECT COUNT(*) FROM material_lots l
        LEFT JOIN material_purchase_items i ON i.id = l.purchase_item_id
        LEFT JOIN material_stock_ledger s ON s.id = l.receipt_ledger_id
        WHERE (i.id IS NULL OR s.id IS NULL)
          AND l.created_at >= ? AND l.created_at < ?
        """,
        (month_start, month_end),
    ).fetchone()[0]
    checks.append({"label": "Lot receipts link to purchase and ledger", "issues": int(evidence_gaps)})
    if evidence_gaps:
        issues.append(f"{evidence_gaps} lot receipt(s) lack purchase or ledger evidence")

    score = max(0, 100 - 10 * len(issues))
    return {
        "month": today.strftime("%B %Y"),
        "score": score,
        "checks": checks,
        "issues": issues,
        "issue_count": len(issues),
        "basis": "Rule-based checklist: 100 points minus 10 per failing check. It is not a certification or audit opinion.",
    }


def _recent_evidence(db):
    rows = db.execute(
        """
        SELECT 'Purchase' AS kind, p.purchase_number AS reference,
               p.supplier_name AS subject, p.purchased_at AS recorded_at,
               u.display_name AS actor
        FROM material_purchases p JOIN users u ON u.id = p.purchased_by
        UNION ALL
        SELECT 'Production', r.run_number, p.name, r.produced_at, u.display_name
        FROM production_runs r
        JOIN products p ON p.id = r.product_id
        JOIN users u ON u.id = r.supervisor_id
        UNION ALL
        SELECT 'Invoice', i.invoice_number, c.name, i.issued_at, u.display_name
        FROM invoices i
        JOIN orders o ON o.id = i.order_id
        JOIN customers c ON c.id = o.customer_id
        JOIN users u ON u.id = i.issued_by
        UNION ALL
        SELECT 'Dispatch', o.order_number, c.name, d.dispatched_at, u.display_name
        FROM dispatches d
        JOIN orders o ON o.id = d.order_id
        JOIN customers c ON c.id = o.customer_id
        JOIN users u ON u.id = d.dispatched_by
        UNION ALL
        SELECT 'Payment', COALESCE(p.reference, 'Payment #' || p.id),
               o.order_number, p.received_at, u.display_name
        FROM payments p
        JOIN orders o ON o.id = p.order_id
        JOIN users u ON u.id = p.received_by
        ORDER BY recorded_at DESC
        LIMIT 100
        """
    ).fetchall()
    return [dict(row) for row in rows]


def get_finance_workspace(selected_order_id=None):
    db = get_db()
    costs = _cost_dna(db)
    customers = _credit_risk(db)
    differences = _invoice_differences(db)
    orders = _order_catalog(db)
    selected_id = None
    if selected_order_id is not None:
        try:
            candidate = int(selected_order_id)
        except (TypeError, ValueError):
            candidate = None
        if candidate in {row["id"] for row in orders}:
            selected_id = candidate
    if selected_id is None and orders:
        selected_id = int(orders[0]["id"])
    journey = _journey(db, selected_id) if selected_id is not None else None
    evidence = (
        _order_evidence(db, selected_id) if selected_id is not None else []
    )
    return {
        "cost_dna": costs,
        "credit_risk": customers,
        "invoice_differences": differences,
        "alert_count": sum(bool(item["issues"]) for item in differences),
        "orders": orders,
        "selected_order_id": selected_id,
        "journey": journey,
        "evidence": evidence or [],
        "recent_evidence": _recent_evidence(db),
        "readiness": _readiness(db),
        "today": date.today().isoformat(),
    }


def get_order_evidence(order_id):
    try:
        parsed_id = int(order_id)
    except (TypeError, ValueError):
        return None
    return _order_evidence(get_db(), parsed_id)

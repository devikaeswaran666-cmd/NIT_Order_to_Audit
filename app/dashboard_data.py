from decimal import Decimal

from app.db import get_db


ROLE_DASHBOARD_COPY = {
    "salesman": (
        "Sales workspace",
        "A record-based view of your customer orders and invoices.",
    ),
    "factory_admin": (
        "Factory operations",
        "Review recorded orders, dispatch-ready work, invoices, and receipts.",
    ),
    "production_supervisor": (
        "Production control",
        "Review saved production runs, actual yield, and ledger-backed materials.",
    ),
    "accountant_auditor": (
        "Audit and finance",
        "A read-only summary of saved invoices, purchases, stock, and audit events.",
    ),
    "owner": (
        "Business overview",
        "A company-wide snapshot calculated from saved SQLite business records.",
    ),
}

ROLE_DASHBOARD_ACTIONS = {
    "salesman": {
        "title": "Plan your next customer promise",
        "description": "Check current ledger stock, active order commitments, and production plans before discussing a delivery date.",
        "button": "Open order promise",
        "secondary": "View my latest orders",
        "secondary_target": "#roleActivity",
        "secondary_icon": "bi-receipt",
        "navigation": (
            ("My sales snapshot", "roleMetrics", "bi-speedometer2"),
            ("My latest orders", "roleActivity", "bi-receipt"),
            ("Sales performance", "roleCharts", "bi-graph-up-arrow"),
        ),
    },
    "factory_admin": {
        "title": "Keep orders, stock, and evidence aligned",
        "description": "Review invoice differences, payment records, dispatch evidence, and business alerts before closing the day.",
        "button": "Review finance and audit alerts",
        "primary_target": "finance",
        "secondary": "View dispatch queue",
        "secondary_target": "#roleActivity",
        "secondary_icon": "bi-truck",
        "navigation": (
            ("Order and payment metrics", "roleMetrics", "bi-clipboard-data"),
            ("Dispatch queue", "roleActivity", "bi-truck"),
        ),
    },
    "production_supervisor": {
        "title": "Plan production against real stock",
        "description": "Use the promise workspace to record dated supply plans, then compare actual production and ledger-backed material balances here.",
        "button": "Open production intelligence",
        "primary_target": "production",
        "secondary": "Review material balances",
        "secondary_target": "#roleStock",
        "secondary_icon": "bi-boxes",
        "navigation": (
            ("Production metrics", "roleMetrics", "bi-speedometer2"),
            ("Production performance", "roleCharts", "bi-activity"),
            ("Raw material balances", "roleStock", "bi-boxes"),
            ("Latest production runs", "roleActivity", "bi-gear"),
        ),
    },
    "accountant_auditor": {
        "title": "Review business signals without changing records",
        "description": "Inspect cost composition, credit exposure, invoice consistency, supporting records, and audit readiness without changing transactions.",
        "button": "Open read-only finance and audit",
        "primary_target": "finance",
        "secondary": "Review recent audit events",
        "secondary_target": "#roleActivity",
        "secondary_icon": "bi-journal-check",
        "navigation": (
            ("Finance snapshot", "roleMetrics", "bi-cash-stack"),
            ("Recent audit events", "roleActivity", "bi-journal-check"),
        ),
    },
    "owner": {
        "title": "See what needs attention across the business",
        "description": "Review live company performance, cost per packet, customer balances, audit readiness, and recorded business alerts.",
        "button": "Review finance, audit, and alerts",
        "primary_target": "finance",
        "secondary": "View business trends",
        "secondary_target": "#roleCharts",
        "secondary_icon": "bi-graph-up-arrow",
        "navigation": (
            ("Business metrics", "roleMetrics", "bi-speedometer2"),
            ("Sales and production trends", "roleCharts", "bi-activity"),
            ("Recent audit activity", "roleActivity", "bi-journal-check"),
        ),
    },
}


def _scalar(db, query, parameters=()):
    row = db.execute(query, parameters).fetchone()
    return row[0] if row is not None and row[0] is not None else 0


def _money(paise):
    return f"₹{Decimal(int(paise or 0)) / Decimal(100):,.2f}"


def _number(value):
    return f"{int(value or 0):,}"


def _quantity(milliunits):
    value = f"{Decimal(int(milliunits or 0)) / Decimal(1000):,.3f}"
    return value.rstrip("0").rstrip(".")


def _metric(label, value, caption, icon, tone):
    return {
        "label": label,
        "value": value,
        "caption": caption,
        "icon": icon,
        "tone": tone,
    }


def _outstanding_paise(db, salesman_id=None):
    parameters = ()
    filter_sql = ""
    if salesman_id is not None:
        filter_sql = "WHERE o.salesman_id = ?"
        parameters = (salesman_id,)
    return _scalar(
        db,
        f"""
        SELECT COALESCE(SUM(MAX(i.total_paise - COALESCE(paid.total_paise, 0), 0)), 0)
        FROM invoices i
        JOIN orders o ON o.id = i.order_id
        LEFT JOIN (
            SELECT order_id, SUM(amount_paise) AS total_paise
            FROM payments
            GROUP BY order_id
        ) paid ON paid.order_id = i.order_id
        {filter_sql}
        """,
        parameters,
    )


def _recent_orders(db, salesman_id=None, dispatch_queue=False):
    filters = []
    parameters = []
    if salesman_id is not None:
        filters.append("o.salesman_id = ?")
        parameters.append(salesman_id)
    if dispatch_queue:
        filters.append("o.status IN ('invoiced', 'partially_dispatched')")
    where_sql = f"WHERE {' AND '.join(filters)}" if filters else ""
    rows = db.execute(
        f"""
        SELECT o.order_number, c.name, o.status,
               substr(o.created_at, 1, 16) AS created_at,
               COALESCE(SUM(oi.quantity_packets), 0) AS quantity_packets,
               COALESCE(i.total_paise, 0) AS total_paise
        FROM orders o
        JOIN customers c ON c.id = o.customer_id
        LEFT JOIN order_items oi ON oi.order_id = o.id
        LEFT JOIN invoices i ON i.order_id = o.id
        {where_sql}
        GROUP BY o.id
        ORDER BY o.created_at DESC, o.id DESC
        LIMIT 6
        """,
        parameters,
    ).fetchall()
    return [
        {
            "title": row["order_number"],
            "subtitle": f"{row['name']} · {row['created_at']}",
            "status": row["status"].replace("_", " ").title(),
            "value": (
                f"{_number(row['quantity_packets'])} packets · {_money(row['total_paise'])}"
            ),
        }
        for row in rows
    ]


def _recent_production_runs(db):
    rows = db.execute(
        """
        SELECT r.run_number, p.name, r.actual_good_packets,
               r.expected_good_packets, r.damaged_packets,
               substr(r.produced_at, 1, 16) AS produced_at
        FROM production_runs r
        JOIN products p ON p.id = r.product_id
        ORDER BY r.produced_at DESC, r.id DESC
        LIMIT 6
        """
    ).fetchall()
    return [
        {
            "title": row["run_number"],
            "subtitle": f"{row['name']} · {row['produced_at']}",
            "status": f"{_number(row['actual_good_packets'])} good packets",
            "value": (
                f"Plan {_number(row['expected_good_packets'])} · "
                f"{_number(row['damaged_packets'])} damaged"
            ),
        }
        for row in rows
    ]


def _recent_audit_events(db, user_id=None):
    where_sql = "WHERE e.user_id = ?" if user_id is not None else ""
    parameters = (user_id,) if user_id is not None else ()
    rows = db.execute(
        f"""
        SELECT e.action, e.entity_type, e.entity_id,
               COALESCE(u.display_name, 'System') AS actor,
               substr(e.created_at, 1, 16) AS created_at
        FROM audit_events e
        LEFT JOIN users u ON u.id = e.user_id
        {where_sql}
        ORDER BY e.created_at DESC, e.id DESC
        LIMIT 6
        """,
        parameters,
    ).fetchall()
    return [
        {
            "title": row["action"].replace(".", " · ").replace("_", " ").title(),
            "subtitle": (
                f"{row['actor']} · {row['entity_type']} "
                f"{row['entity_id'] or ''} · {row['created_at']}"
            ),
            "status": "Audit event",
            "value": "",
        }
        for row in rows
    ]


def _raw_material_stock(db):
    rows = db.execute(
        """
        SELECT m.name, m.unit, COALESCE(SUM(l.quantity_milliunits), 0) AS balance
        FROM raw_materials m
        LEFT JOIN material_stock_ledger l ON l.raw_material_id = m.id
        GROUP BY m.id
        HAVING m.active = 1 OR COALESCE(SUM(l.quantity_milliunits), 0) != 0
        ORDER BY m.name
        LIMIT 8
        """
    ).fetchall()
    return [
        {
            "name": row["name"],
            "balance": f"{_quantity(row['balance'])} {row['unit']}",
        }
        for row in rows
    ]


def _raw_stock_value_paise(db):
    return _scalar(
        db,
        """
        SELECT COALESCE(SUM(
            CAST((COALESCE(balance.quantity_milliunits, 0) * m.purchase_price_paise + 500) / 1000 AS INTEGER)
        ), 0)
        FROM raw_materials m
        LEFT JOIN (
            SELECT raw_material_id, SUM(quantity_milliunits) AS quantity_milliunits
            FROM material_stock_ledger
            GROUP BY raw_material_id
        ) balance ON balance.raw_material_id = m.id
        """,
    )


def _monthly_sales_chart(db, salesman_id=None):
    filter_sql = ""
    parameters = ()
    if salesman_id is not None:
        filter_sql = "WHERE o.salesman_id = ?"
        parameters = (salesman_id,)
    rows = db.execute(
        f"""
        SELECT substr(i.issued_at, 1, 7) AS period,
               SUM(i.total_paise) AS total_paise
        FROM invoices i
        JOIN orders o ON o.id = i.order_id
        {filter_sql}
        GROUP BY substr(i.issued_at, 1, 7)
        ORDER BY period DESC
        LIMIT 6
        """,
        parameters,
    ).fetchall()
    rows = list(reversed(rows))
    return {
        "id": "salesTrendChart",
        "title": "Invoiced sales trend",
        "description": "Invoice totals grouped by month from saved records.",
        "format": "currency",
        "labels": [row["period"] for row in rows],
        "values": [int(row["total_paise"]) for row in rows],
    }


def _monthly_production_chart(db):
    rows = db.execute(
        """
        SELECT substr(produced_at, 1, 7) AS period,
               SUM(actual_good_packets) AS good_packets,
               SUM(expected_good_packets) AS planned_packets
        FROM production_runs
        GROUP BY substr(produced_at, 1, 7)
        ORDER BY period DESC
        LIMIT 6
        """
    ).fetchall()
    rows = list(reversed(rows))
    return {
        "id": "productionTrendChart",
        "title": "Production performance",
        "description": "Good packets compared with batch plans by month.",
        "format": "quantity",
        "labels": [row["period"] for row in rows],
        "planned": [int(row["planned_packets"]) for row in rows],
        "actual": [int(row["good_packets"]) for row in rows],
    }


def _factory_overview(db, role, user_id):
    sales_filter = "WHERE o.salesman_id = ?" if role == "salesman" else ""
    sales_params = (user_id,) if role == "salesman" else ()
    invoice_paise = _scalar(
        db,
        f"""
        SELECT COALESCE(SUM(i.total_paise), 0)
        FROM invoices i JOIN orders o ON o.id = i.order_id
        {sales_filter}
        """,
        sales_params,
    )
    order_counts = db.execute(
        f"""
        SELECT COUNT(*) AS order_count,
               COALESCE(SUM(CASE WHEN o.status IN ('pending_verification', 'verified')
                                 THEN 1 ELSE 0 END), 0) AS pending_count,
               COALESCE(SUM(items.packets), 0) AS ordered_packets,
               COALESCE(SUM(dispatch_totals.packets), 0) AS dispatched_packets
        FROM orders o
        LEFT JOIN (
            SELECT order_id, SUM(quantity_packets) AS packets
            FROM order_items GROUP BY order_id
        ) items ON items.order_id = o.id
        LEFT JOIN (
            SELECT order_id, SUM(quantity_packets) AS packets
            FROM dispatches GROUP BY order_id
        ) dispatch_totals ON dispatch_totals.order_id = o.id
        {sales_filter}
        """,
        sales_params,
    ).fetchone()
    production = db.execute(
        """
        SELECT COALESCE(SUM(actual_good_packets), 0) AS good,
               COALESCE(SUM(expected_good_packets), 0) AS planned,
               COALESCE(SUM(damaged_packets), 0) AS damaged
        FROM production_runs
        """
    ).fetchone()
    payments_paise = _scalar(db, "SELECT COALESCE(SUM(amount_paise), 0) FROM payments")
    material_count = _scalar(db, "SELECT COUNT(*) FROM raw_materials WHERE active = 1")
    zero_materials = _scalar(
        db,
        """
        SELECT COUNT(*) FROM (
            SELECT m.id
            FROM raw_materials m LEFT JOIN material_stock_ledger l ON l.raw_material_id = m.id
            WHERE m.active = 1 GROUP BY m.id
            HAVING COALESCE(SUM(l.quantity_milliunits), 0) <= 0
        )
        """,
    )
    finished_packets = _scalar(
        db,
        "SELECT COALESCE(SUM(quantity_packets), 0) FROM finished_goods_stock_ledger",
    )
    yield_pct = (
        min(100, round(production["good"] * 100 / production["planned"]))
        if production["planned"]
        else None
    )
    efficiency = (
        min(100, round(production["good"] * 100 / (production["good"] + production["damaged"])))
        if production["good"] + production["damaged"]
        else None
    )
    fulfilment = (
        min(100, round(order_counts["dispatched_packets"] * 100 / order_counts["ordered_packets"]))
        if order_counts["ordered_packets"]
        else None
    )
    financial_health = (
        min(100, round(payments_paise * 100 / invoice_paise))
        if invoice_paise
        else None
    )
    inventory_risk = (
        min(100, round(zero_materials * 100 / material_count))
        if material_count
        else None
    )
    readiness_score = None
    readiness_issues = []
    if role in ("factory_admin", "accountant_auditor", "owner"):
        from app.finance_intelligence import get_finance_workspace

        readiness = get_finance_workspace()["readiness"]
        readiness_score = readiness["score"]
        readiness_issues = readiness["issues"]

    def gauge(label, value, icon, caption, invert=False):
        if value is None and label == "Audit readiness" and role not in (
            "factory_admin", "accountant_auditor", "owner"
        ):
            status = "Role restricted"
            status_class = "unknown"
        elif value is None:
            status = "No saved data"
            status_class = "unknown"
        elif invert:
            status = "Clear" if value == 0 else "Review stock"
            status_class = "good" if value == 0 else "watch"
        else:
            status = "Strong" if value >= 90 else "Steady" if value >= 75 else "Needs review"
            status_class = "good" if value >= 75 else "watch"
        return {
            "label": label,
            "value": value,
            "display": f"{value}%" if value is not None else "—",
            "icon": icon,
            "caption": caption,
            "status": status,
            "status_class": status_class,
        }

    raw_stock = _raw_material_stock(db)
    delayed_count = None
    # The current order schema has no requested/committed delivery date field.
    recent = _recent_audit_events(
        db, user_id if role == "salesman" else None
    )[:6]
    alert_rows = []
    if order_counts["pending_count"]:
        alert_rows.append({
            "title": f"{_number(order_counts['pending_count'])} orders awaiting review",
            "detail": "Verification or approval is still pending.",
            "icon": "bi-hourglass-split",
            "tone": "watch",
        })
    missing_invoice = _scalar(
        db,
        """
        SELECT COUNT(*) FROM orders o
        LEFT JOIN invoices i ON i.order_id = o.id
        WHERE o.status IN ('invoiced', 'partially_dispatched', 'dispatched')
          AND i.id IS NULL
        """,
    )
    if missing_invoice:
        alert_rows.append({
            "title": f"{_number(missing_invoice)} completed-stage orders lack an invoice",
            "detail": "Review invoice evidence before audit close.",
            "icon": "bi-receipt",
            "tone": "critical",
        })
    if zero_materials:
        alert_rows.append({
            "title": f"{_number(zero_materials)} raw materials have no positive ledger balance",
            "detail": "Confirm stock availability before promising production.",
            "icon": "bi-boxes",
            "tone": "watch",
        })
    for issue in readiness_issues[:3]:
        if not any(issue in alert["title"] for alert in alert_rows):
            alert_rows.append({
                "title": issue,
                "detail": "Flagged by the rule-based audit-readiness checklist.",
                "icon": "bi-shield-exclamation",
                "tone": "critical",
            })
    stock_moves = db.execute(
        """
        SELECT period, SUM(receipts) AS receipts, SUM(issues) AS issues
        FROM (
            SELECT substr(created_at, 1, 7) AS period,
                   SUM(CASE WHEN quantity_milliunits > 0 THEN 1 ELSE 0 END) AS receipts,
                   SUM(CASE WHEN quantity_milliunits < 0 THEN 1 ELSE 0 END) AS issues
            FROM material_stock_ledger GROUP BY substr(created_at, 1, 7)
            UNION ALL
            SELECT substr(created_at, 1, 7),
                   SUM(CASE WHEN quantity_packets > 0 THEN 1 ELSE 0 END),
                   SUM(CASE WHEN quantity_packets < 0 THEN 1 ELSE 0 END)
            FROM finished_goods_stock_ledger GROUP BY substr(created_at, 1, 7)
        )
        GROUP BY period ORDER BY period DESC LIMIT 6
        """
    ).fetchall()
    stock_moves = list(reversed(stock_moves))
    stock_chart = {
        "id": "stockMovementChart",
        "title": "Stock ledger movement count",
        "description": "Receipt/output entries and issue/dispatch entries per month; quantity units are not combined.",
        "format": "movement",
        "labels": [row["period"] for row in stock_moves],
        "receipts": [int(row["receipts"] or 0) for row in stock_moves],
        "issues": [int(row["issues"] or 0) for row in stock_moves],
    }
    return {
        "gauges": [
            gauge("Factory performance", yield_pct, "bi-speedometer2", "Good production packets vs planned packets."),
            gauge("Production efficiency", efficiency, "bi-gear-wide-connected", "Good packets as a share of good plus recorded damaged packets."),
            gauge("Inventory risk", inventory_risk, "bi-boxes", "Share of active materials at zero or negative ledger stock.", invert=True),
            gauge("Order fulfilment", fulfilment, "bi-truck", "Dispatched packets as a share of ordered packets."),
            gauge("Financial health", financial_health, "bi-cash-stack", "Recorded receipts as a share of invoiced value."),
            gauge(
                "Audit readiness",
                readiness_score,
                "bi-shield-check",
                "Rule-based checklist; not a certification."
                if readiness_score is not None
                else "Audit readiness is restricted to finance and owner roles.",
            ),
        ],
        "sales_summary": _money(invoice_paise),
        "production_summary": _number(production["good"]),
        "raw_material_count": _number(material_count),
        "raw_stock": raw_stock,
        "finished_stock": _number(finished_packets),
        "pending_orders": _number(order_counts["pending_count"]),
        "delayed_deliveries": "Not tracked",
        "delayed_delivery_note": "No promised delivery dates are stored in the current database.",
        "outstanding": _money(_outstanding_paise(db, user_id if role == "salesman" else None)),
        "recent_activity": recent,
        "alerts": alert_rows,
        "charts": [_monthly_production_chart(db), _monthly_sales_chart(db, user_id if role == "salesman" else None), stock_chart],
        "role_limited": role == "salesman",
    }


def get_dashboard_data(role, user_id):
    db = get_db()
    title, description = ROLE_DASHBOARD_COPY[role]
    data = {
        "workspace": title,
        "description": description,
        "metrics": [],
        "activity_title": "Recent business activity",
        "activity": [],
        "activity_empty": "No business transactions have been recorded yet.",
        "stock": [],
        "charts": [],
        "read_only": role == "accountant_auditor",
        "actions": ROLE_DASHBOARD_ACTIONS[role],
    }

    if role == "salesman":
        row = db.execute(
            """
            SELECT COUNT(*) AS order_count,
                   SUM(CASE WHEN status IN ('pending_verification', 'verified')
                            THEN 1 ELSE 0 END) AS pending_count,
                   SUM(CASE WHEN status IN ('approved', 'invoiced', 'partially_dispatched')
                            THEN 1 ELSE 0 END) AS approved_count,
                   SUM(CASE WHEN status = 'dispatched' THEN 1 ELSE 0 END) AS dispatched_count,
                   COUNT(DISTINCT customer_id) AS customer_count
            FROM orders
            WHERE salesman_id = ?
            """,
            (user_id,),
        ).fetchone()
        sales_paise = _scalar(
            db,
            """
            SELECT COALESCE(SUM(i.total_paise), 0)
            FROM invoices i
            JOIN orders o ON o.id = i.order_id
            WHERE o.salesman_id = ?
            """,
            (user_id,),
        )
        data["metrics"] = [
            _metric("My orders", _number(row["order_count"]), "Orders I created", "bi-receipt", "violet"),
            _metric("Pending review", _number(row["pending_count"]), "Awaiting verification or approval", "bi-hourglass-split", "amber"),
            _metric("Approved / invoiced", _number(row["approved_count"]), "Past the review stage", "bi-patch-check", "mint"),
            _metric("Dispatched", _number(row["dispatched_count"]), "Orders marked dispatched", "bi-truck", "rose"),
            _metric("Customers served", _number(row["customer_count"]), "Customers on my orders", "bi-people", "mint"),
            _metric("Invoiced sales", _money(sales_paise), "Invoice totals, not sample values", "bi-graph-up-arrow", "violet"),
        ]
        data["activity_title"] = "My latest orders"
        data["activity"] = _recent_orders(db, salesman_id=user_id)
        data["activity_empty"] = "Your order list is empty. Order entry will be added in a later workflow phase."
        data["charts"] = [_monthly_sales_chart(db, salesman_id=user_id)]

    elif role == "factory_admin":
        awaiting = _scalar(
            db,
            "SELECT COUNT(*) FROM orders WHERE status IN ('pending_verification', 'verified')",
        )
        dispatch_queue = _scalar(
            db,
            "SELECT COUNT(*) FROM orders WHERE status IN ('invoiced', 'partially_dispatched')",
        )
        finished_packets = _scalar(
            db,
            "SELECT COALESCE(SUM(quantity_packets), 0) FROM finished_goods_stock_ledger",
        )
        invoice_count = _scalar(db, "SELECT COUNT(*) FROM invoices")
        payment_total = _scalar(db, "SELECT COALESCE(SUM(amount_paise), 0) FROM payments")
        data["metrics"] = [
            _metric("Awaiting review", _number(awaiting), "Verification or approval stage", "bi-clipboard-check", "violet"),
            _metric("Dispatch queue", _number(dispatch_queue), "Invoiced orders awaiting dispatch", "bi-truck", "amber"),
            _metric("Finished stock", f"{_number(finished_packets)} packets", "Ledger-derived balance", "bi-box-seam", "mint"),
            _metric("GST invoices", _number(invoice_count), "Saved invoice records", "bi-receipt-cutoff", "rose"),
            _metric("Customer outstanding", _money(_outstanding_paise(db)), "Invoice totals less recorded payments", "bi-cash-coin", "amber"),
            _metric("Payments received", _money(payment_total), "Saved payment records", "bi-wallet2", "mint"),
        ]
        data["activity_title"] = "Dispatch queue"
        data["activity"] = _recent_orders(db, dispatch_queue=True)
        data["activity_empty"] = "No invoiced orders are waiting for dispatch."

    elif role == "production_supervisor":
        row = db.execute(
            """
            SELECT COUNT(*) AS run_count,
                   COALESCE(SUM(actual_good_packets), 0) AS good_packets,
                   COALESCE(SUM(expected_good_packets), 0) AS planned_packets,
                   COALESCE(SUM(damaged_packets), 0) AS damaged_packets
            FROM production_runs
            """
        ).fetchone()
        yield_percent = (
            f"{row['good_packets'] * 100 / row['planned_packets']:.1f}%"
            if row["planned_packets"]
            else "—"
        )
        material_count = _scalar(
            db,
            "SELECT COUNT(*) FROM raw_materials WHERE active = 1",
        )
        data["metrics"] = [
            _metric("Production runs", _number(row["run_count"]), "Saved batch records", "bi-gear", "violet"),
            _metric("Good packets", _number(row["good_packets"]), "Recorded production output", "bi-box-seam", "mint"),
            _metric("Average yield", yield_percent, "Good packets divided by planned packets", "bi-speedometer2", "amber"),
            _metric("Damaged packets", _number(row["damaged_packets"]), "Recorded batch damage", "bi-exclamation-triangle", "rose"),
            _metric("Materials tracked", _number(material_count), "Active raw material records", "bi-droplet-half", "violet"),
        ]
        data["activity_title"] = "Latest production runs"
        data["activity"] = _recent_production_runs(db)
        data["activity_empty"] = "No production runs have been recorded yet."
        data["stock"] = _raw_material_stock(db)
        data["charts"] = [_monthly_production_chart(db)]

    elif role == "accountant_auditor":
        invoice_totals = db.execute(
            """
            SELECT COUNT(*) AS invoice_count,
                   COALESCE(SUM(cgst_paise + sgst_paise + igst_paise), 0) AS gst_paise
            FROM invoices
            """
        ).fetchone()
        payment_total = _scalar(db, "SELECT COALESCE(SUM(amount_paise), 0) FROM payments")
        purchase_count = _scalar(db, "SELECT COUNT(*) FROM material_purchases")
        audit_count = _scalar(db, "SELECT COUNT(*) FROM audit_events")
        data["metrics"] = [
            _metric("GST invoices", _number(invoice_totals["invoice_count"]), "Saved invoice records", "bi-receipt-cutoff", "violet"),
            _metric("Invoiced GST", _money(invoice_totals["gst_paise"]), "CGST + SGST + IGST from invoices", "bi-percent", "amber"),
            _metric("Payments received", _money(payment_total), "Recorded customer receipts", "bi-wallet2", "mint"),
            _metric("Purchase records", _number(purchase_count), "Saved purchase headers", "bi-bag-check", "rose"),
            _metric("Raw stock valuation", _money(_raw_stock_value_paise(db)), "Ledger balance × current material price", "bi-boxes", "violet"),
            _metric("Audit events", _number(audit_count), "Append-only event records", "bi-journal-check", "mint"),
        ]
        data["activity_title"] = "Recent audit events · read-only"
        data["activity"] = _recent_audit_events(db)
        data["activity_empty"] = "No audit events have been recorded."

    elif role == "owner":
        invoice_total = _scalar(db, "SELECT COALESCE(SUM(total_paise), 0) FROM invoices")
        production = db.execute(
            """
            SELECT COALESCE(SUM(actual_good_packets), 0) AS good_packets,
                   COALESCE(SUM(expected_good_packets), 0) AS planned_packets
            FROM production_runs
            """
        ).fetchone()
        production_cost = _scalar(
            db,
            """
            SELECT
                COALESCE((
                    SELECT SUM(labour_cost_paise + utilities_cost_paise)
                    FROM production_runs
                ), 0)
                + COALESCE((
                    SELECT SUM(CAST(
                        (actual_quantity_milliunits * unit_cost_paise + 500) / 1000
                        AS INTEGER
                    ))
                    FROM production_consumption
                ), 0)
            """,
        )
        finished_packets = _scalar(
            db,
            "SELECT COALESCE(SUM(quantity_packets), 0) FROM finished_goods_stock_ledger",
        )
        raw_material_count = _scalar(
            db,
            "SELECT COUNT(*) FROM raw_materials WHERE active = 1",
        )
        pending_orders = _scalar(
            db,
            "SELECT COUNT(*) FROM orders WHERE status IN ('pending_verification', 'verified')",
        )
        yield_percent = (
            f"{production['good_packets'] * 100 / production['planned_packets']:.1f}%"
            if production["planned_packets"]
            else "—"
        )
        data["metrics"] = [
            _metric("Invoiced sales", _money(invoice_total), "Total issued invoice value", "bi-graph-up-arrow", "violet"),
            _metric("Good packets", _number(production["good_packets"]), "Saved production output", "bi-box-seam", "mint"),
            _metric("Production cost", _money(production_cost), "Recorded materials + labour + utilities", "bi-calculator", "amber"),
            _metric("Finished stock", f"{_number(finished_packets)} packets", "Ledger-derived balance", "bi-boxes", "rose"),
            _metric("Pending orders", _number(pending_orders), "Awaiting verification or approval", "bi-hourglass-split", "amber"),
            _metric("Customer outstanding", _money(_outstanding_paise(db)), "Invoice totals less recorded payments", "bi-cash-coin", "violet"),
            _metric("Raw materials", _number(raw_material_count), "Active material records", "bi-droplet-half", "mint"),
            _metric("Production yield", yield_percent, "Good packets divided by planned packets", "bi-speedometer2", "rose"),
        ]
        data["activity_title"] = "Recent audit activity"
        data["activity"] = _recent_audit_events(db)
        data["activity_empty"] = "No business activity has been recorded yet."
        data["charts"] = [_monthly_sales_chart(db), _monthly_production_chart(db)]

    data["factory_overview"] = _factory_overview(db, role, user_id)
    return data

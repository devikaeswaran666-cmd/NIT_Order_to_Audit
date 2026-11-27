import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone

from app.inventory_intelligence import allocate_from_expiring_lots
from decimal import Decimal, InvalidOperation, ROUND_CEILING

from app.bom import current_bom_items
from app.db import get_db, record_audit_event

WASTE_REASONS = {
    "process_spill": "Process spill",
    "overfill": "Overfill",
    "quality_reject": "Quality rejection",
    "setup_loss": "Setup loss",
    "packaging_damage": "Packaging damage",
    "equipment_issue": "Equipment issue",
    "other": "Other",
}


def _integer(value, message, minimum=0, maximum=1_000_000):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message) from None
    if not number.is_finite() or number != number.to_integral_value():
        raise ValueError(message)
    parsed = int(number)
    if not minimum <= parsed <= maximum:
        raise ValueError(message)
    return parsed


def _milliunits(value, message, allow_zero=True):
    try:
        number = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message) from None
    if not number.is_finite():
        raise ValueError(message)
    scaled = number * 1000
    if scaled != scaled.to_integral_value():
        raise ValueError("Material quantities can have at most three decimal places.")
    parsed = int(scaled)
    if parsed < 0 or (parsed == 0 and not allow_zero) or parsed > 10**12:
        raise ValueError(message)
    return parsed


def _paise(value, message):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(message) from None
    if not amount.is_finite() or amount < 0:
        raise ValueError(message)
    paise = amount * 100
    if paise != paise.to_integral_value() or paise > 10**12:
        raise ValueError("Costs must be non-negative and use at most two decimals.")
    return int(paise)


def _format_money(paise):
    return f"₹{Decimal(int(paise or 0)) / 100:,.2f}"


def _format_quantity(milliunits):
    value = f"{Decimal(int(milliunits or 0)) / 1000:,.3f}"
    return value.rstrip("0").rstrip(".")


def _material_balance(db, material_id):
    row = db.execute(
        """
        SELECT COALESCE(SUM(quantity_milliunits), 0)
        FROM material_stock_ledger
        WHERE raw_material_id = ?
        """,
        (material_id,),
    ).fetchone()
    return int(row[0] or 0)


def _bom_for_product(db, product_id):
    items = current_bom_items(db, product_id)
    if not items:
        raise ValueError("This product has no active BOM. Add a BOM before simulating production.")
    return items


def _scaled_quantity(planned_quantity_milliunits, target_packets, base_packets):
    return int(
        (
            Decimal(int(planned_quantity_milliunits) * target_packets)
            / Decimal(base_packets)
        ).to_integral_value(rounding=ROUND_CEILING)
    )


def _yield_baseline(db, product_id):
    runs = db.execute(
        """
        SELECT expected_good_packets, actual_good_packets, damaged_packets
        FROM production_runs
        WHERE product_id = ?
        ORDER BY produced_at DESC, id DESC
        LIMIT 100
        """,
        (product_id,),
    ).fetchall()
    planned = sum(int(run["expected_good_packets"]) for run in runs)
    good = sum(int(run["actual_good_packets"]) for run in runs)
    damaged = sum(int(run["damaged_packets"]) for run in runs)
    return {
        "batch_count": len(runs),
        "planned_packets": planned,
        "good_packets": good,
        "damaged_packets": damaged,
        "yield_percent": round(good * 100 / planned, 2) if planned else None,
        "damage_percent": round(damaged * 100 / planned, 2) if planned else None,
    }


def _cost_baseline(db, product_id):
    rows = db.execute(
        """
        SELECT r.id, r.actual_good_packets,
               r.labour_cost_paise, r.utilities_cost_paise,
               COALESCE(SUM(
                   (c.actual_quantity_milliunits * c.unit_cost_paise + 500) / 1000
               ), 0) AS material_cost_paise
        FROM production_runs r
        LEFT JOIN production_consumption c ON c.production_run_id = r.id
        WHERE r.product_id = ? AND r.actual_good_packets > 0
        GROUP BY r.id
        ORDER BY r.produced_at DESC, r.id DESC
        LIMIT 100
        """,
        (product_id,),
    ).fetchall()
    if not rows:
        return {
            "batch_count": 0,
            "material_paise_per_packet": 0,
            "labour_paise_per_packet": 0,
            "utilities_paise_per_packet": 0,
        }
    total_good = sum(int(row["actual_good_packets"]) for row in rows)
    return {
        "batch_count": len(rows),
        "material_paise_per_packet": sum(
            int(row["material_cost_paise"]) for row in rows
        )
        // total_good,
        "labour_paise_per_packet": sum(
            int(row["labour_cost_paise"]) for row in rows
        )
        // total_good,
        "utilities_paise_per_packet": sum(
            int(row["utilities_cost_paise"]) for row in rows
        )
        // total_good,
    }


def _simulation_materials(db, product_id, target_packets):
    bom = _bom_for_product(db, product_id)
    base_packets = max(int(item["expected_good_packets"]) for item in bom)
    materials = []
    for item in bom:
        required = _scaled_quantity(
            item["planned_quantity_milliunits"], target_packets, base_packets
        )
        balance = _material_balance(db, item["raw_material_id"])
        price = int(item["purchase_price_paise"])
        estimated_cost = (required * price + 999) // 1000
        materials.append(
            {
                "id": item["raw_material_id"],
                "name": item["name"],
                "unit": item["unit"],
                "required_milliunits": required,
                "required": f"{_format_quantity(required)} {item['unit']}",
                "balance_milliunits": balance,
                "balance": f"{_format_quantity(balance)} {item['unit']}",
                "projected_milliunits": balance - required,
                "projected": f"{_format_quantity(balance - required)} {item['unit']}",
                "sufficient": balance >= required,
                "unit_cost_paise": price,
                "estimated_cost_paise": estimated_cost,
                "estimated_cost": _format_money(estimated_cost),
            }
        )
    return bom, materials, base_packets


def simulate_bom(product_id, target_packets):
    db = get_db()
    product_id = _integer(product_id, "Choose a product.", minimum=1)
    target_packets = _integer(
        target_packets,
        "Enter a whole-packet production quantity from 1 to 1,000,000.",
        minimum=1,
    )
    product = db.execute(
        "SELECT id, name FROM products WHERE id = ? AND active = 1",
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError("That product is no longer active.")
    bom, materials, base_packets = _simulation_materials(
        db, product_id, target_packets
    )
    historical = _cost_baseline(db, product_id)
    material_cost = sum(row["estimated_cost_paise"] for row in materials)
    labour_cost = historical["labour_paise_per_packet"] * target_packets
    utilities_cost = historical["utilities_paise_per_packet"] * target_packets
    run_version = bom[0]["bom_version_number"]
    return {
        "product": product["name"],
        "target_packets": target_packets,
        "bom_basis_packets": base_packets,
        "bom_version": run_version,
        "materials": materials,
        "all_materials_available": all(row["sufficient"] for row in materials),
        "estimated_material_cost_paise": material_cost,
        "estimated_labour_cost_paise": labour_cost,
        "estimated_utilities_cost_paise": utilities_cost,
        "estimated_total_cost_paise": material_cost + labour_cost + utilities_cost,
        "estimated_cost_per_packet_paise": (
            (material_cost + labour_cost + utilities_cost) // target_packets
        ),
        "historical_cost_batches": historical["batch_count"],
        "simulation_only": True,
    }


def compare_production_plans(product_id, scenarios):
    if not isinstance(scenarios, list) or not 2 <= len(scenarios) <= 4:
        raise ValueError("Compare between two and four production plans.")
    db = get_db()
    product_id = _integer(product_id, "Choose a product.", minimum=1)
    product = db.execute(
        "SELECT id, name FROM products WHERE id = ? AND active = 1",
        (product_id,),
    ).fetchone()
    if product is None:
        raise ValueError("That product is no longer active.")

    historical_yield = _yield_baseline(db, product_id)
    historical_cost = _cost_baseline(db, product_id)
    results = []
    seen_names = set()
    for index, scenario in enumerate(scenarios, start=1):
        if not isinstance(scenario, dict):
            raise ValueError("Each production plan must include a name and quantity.")
        name = str(scenario.get("name", "")).strip()[:40]
        normalized_name = name.casefold()
        if not name or normalized_name in seen_names:
            raise ValueError("Give each production plan a unique name.")
        seen_names.add(normalized_name)
        target = _integer(
            scenario.get("packets"),
            f"Plan {index} must have a whole-packet output from 1 to 1,000,000.",
            minimum=1,
        )
        _bom, materials, _base = _simulation_materials(db, product_id, target)
        material_cost = sum(row["estimated_cost_paise"] for row in materials)
        labour_cost = historical_cost["labour_paise_per_packet"] * target
        utilities_cost = historical_cost["utilities_paise_per_packet"] * target
        if historical_yield["yield_percent"] is None:
            expected_good = target
            expected_damage = 0
        else:
            expected_good = int(
                (Decimal(target) * Decimal(historical_yield["good_packets"])
                 / Decimal(historical_yield["planned_packets"]))
                .to_integral_value(rounding=ROUND_CEILING)
            )
            expected_damage = int(
                (Decimal(target) * Decimal(historical_yield["damaged_packets"])
                 / Decimal(historical_yield["planned_packets"]))
                .to_integral_value(rounding=ROUND_CEILING)
            )
        total_cost = material_cost + labour_cost + utilities_cost
        results.append(
            {
                "name": name,
                "planned_packets": target,
                "expected_good_packets": expected_good,
                "expected_damaged_packets": expected_damage,
                "materials": materials,
                "materials_available": all(item["sufficient"] for item in materials),
                "material_cost_paise": material_cost,
                "labour_cost_paise": labour_cost,
                "utilities_cost_paise": utilities_cost,
                "total_cost_paise": total_cost,
                "cost_per_expected_good_packet_paise": (
                    total_cost // expected_good if expected_good else 0
                ),
            }
        )
    return {
        "product": product["name"],
        "scenarios": results,
        "historical_batches": historical_yield["batch_count"],
        "historical_yield_percent": historical_yield["yield_percent"],
        "forecast_basis": (
            "Recent saved batches for this product"
            if historical_yield["batch_count"]
            else "No history: assumes planned packets become good packets and no damage"
        ),
        "simulation_only": True,
    }


def _fingerprint(db, run_id):
    run = db.execute(
        """
        SELECT r.id, r.run_number, r.product_id, p.name AS product,
               r.expected_good_packets, r.actual_good_packets,
               r.damaged_packets, r.produced_at,
               u.display_name AS supervisor,
               v.version_number AS bom_version
        FROM production_runs r
        JOIN products p ON p.id = r.product_id
        JOIN users u ON u.id = r.supervisor_id
        LEFT JOIN bom_versions v ON v.id = r.bom_version_id
        WHERE r.id = ?
        """,
        (run_id,),
    ).fetchone()
    if run is None:
        raise ValueError("That production batch does not exist.")
    rows = db.execute(
        """
        SELECT m.name, m.unit, c.planned_quantity_milliunits,
               c.actual_quantity_milliunits, c.unit_cost_paise
        FROM production_consumption c
        JOIN raw_materials m ON m.id = c.raw_material_id
        WHERE c.production_run_id = ?
        ORDER BY m.name
        """,
        (run_id,),
    ).fetchall()
    signature = json.dumps(
        {
            "run_number": run["run_number"],
            "materials": [
                [
                    row["name"],
                    row["planned_quantity_milliunits"],
                    row["actual_quantity_milliunits"],
                ]
                for row in rows
            ],
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    materials = []
    for row in rows:
        planned = int(row["planned_quantity_milliunits"])
        actual = int(row["actual_quantity_milliunits"])
        variance = actual - planned
        materials.append(
            {
                "name": row["name"],
                "unit": row["unit"],
                "planned_milliunits": planned,
                "actual_milliunits": actual,
                "planned": f"{_format_quantity(planned)} {row['unit']}",
                "actual": f"{_format_quantity(actual)} {row['unit']}",
                "variance_milliunits": variance,
                "variance": f"{_format_quantity(variance)} {row['unit']}",
                "variance_percent": (
                    round(variance * 100 / planned, 2) if planned else None
                ),
                "cost_paise": (actual * int(row["unit_cost_paise"]) + 500) // 1000,
                "fingerprint_ratio": (
                    round(actual * 100 / planned, 2) if planned else 0
                ),
            }
        )
    expected = int(run["expected_good_packets"])
    good = int(run["actual_good_packets"])
    return {
        "id": run["id"],
        "run_number": run["run_number"],
        "product": run["product"],
        "produced_at": run["produced_at"],
        "supervisor": run["supervisor"],
        "bom_version": run["bom_version"],
        "fingerprint": hashlib.sha256(signature).hexdigest()[:16].upper(),
        "planned_packets": expected,
        "good_packets": good,
        "damaged_packets": int(run["damaged_packets"]),
        "yield_percent": round(good * 100 / expected, 2) if expected else 0,
        "materials": materials,
    }


def get_production_workspace(selected_run_id=None):
    db = get_db()
    products = db.execute(
        """
        SELECT id, sku, name, pack_size
        FROM products
        WHERE active = 1
        ORDER BY name
        """
    ).fetchall()
    bom_catalog = []
    for product in products:
        items = current_bom_items(db, product["id"])
        bom_catalog.append(
            {
                "product_id": int(product["id"]),
                "product": product["name"],
                "bom_version": (
                    int(items[0]["bom_version_number"])
                    if items and items[0]["bom_version_number"] is not None
                    else None
                ),
                "base_packets": (
                    max(int(item["expected_good_packets"]) for item in items)
                    if items
                    else None
                ),
                "items": [
                    {
                        "material_id": int(item["raw_material_id"]),
                        "name": item["name"],
                        "unit": item["unit"],
                        "planned_quantity_milliunits": int(
                            item["planned_quantity_milliunits"]
                        ),
                        "planned_quantity": _format_quantity(
                            item["planned_quantity_milliunits"]
                        ),
                        "unit_cost_paise": int(item["purchase_price_paise"]),
                    }
                    for item in items
                ],
            }
        )
    materials = db.execute(
        """
        SELECT id, sku, name, unit, purchase_price_paise
        FROM raw_materials
        WHERE active = 1
        ORDER BY name
        """
    ).fetchall()
    runs = db.execute(
        """
        SELECT r.id, r.run_number, p.name AS product,
               r.actual_good_packets, r.expected_good_packets,
               substr(r.produced_at, 1, 16) AS produced_at
        FROM production_runs r
        JOIN products p ON p.id = r.product_id
        ORDER BY r.produced_at DESC, r.id DESC
        LIMIT 40
        """
    ).fetchall()
    selected_id = None
    if runs:
        allowed_ids = {int(run["id"]) for run in runs}
        try:
            candidate = int(selected_run_id) if selected_run_id else int(runs[0]["id"])
        except (TypeError, ValueError):
            candidate = int(runs[0]["id"])
        if candidate in allowed_ids:
            selected_id = candidate

    yield_rows = db.execute(
        """
        SELECT p.id AS product_id, p.name AS product,
               COUNT(*) AS batch_count,
               SUM(r.expected_good_packets) AS planned_packets,
               SUM(r.actual_good_packets) AS good_packets,
               SUM(r.damaged_packets) AS damaged_packets
        FROM production_runs r
        JOIN products p ON p.id = r.product_id
        GROUP BY p.id
        ORDER BY MAX(r.produced_at) DESC, p.name
        LIMIT 10
        """
    ).fetchall()
    yield_learning = []
    for row in yield_rows:
        planned = int(row["planned_packets"] or 0)
        good = int(row["good_packets"] or 0)
        damaged = int(row["damaged_packets"] or 0)
        yield_learning.append(
            {
                "product_id": row["product_id"],
                "product": row["product"],
                "batch_count": int(row["batch_count"]),
                "planned_packets": planned,
                "good_packets": good,
                "damaged_packets": damaged,
                "yield_percent": round(good * 100 / planned, 2) if planned else 0,
                "damage_percent": (
                    round(damaged * 100 / planned, 2) if planned else 0
                ),
                "average_good_per_batch": round(good / row["batch_count"], 1),
            }
        )

    waste_rows = db.execute(
        """
        SELECT w.reason_code, m.unit, COUNT(*) AS entry_count,
               COALESCE(SUM(w.quantity_milliunits), 0) AS quantity_milliunits,
               COUNT(DISTINCT w.production_run_id) AS batch_count
        FROM production_waste_reasons w
        LEFT JOIN raw_materials m ON m.id = w.raw_material_id
        GROUP BY w.reason_code, m.unit
        ORDER BY entry_count DESC, quantity_milliunits DESC
        """
    ).fetchall()
    waste_intelligence = [
        {
            "reason_code": row["reason_code"],
            "reason": WASTE_REASONS[row["reason_code"]],
            "unit": row["unit"],
            "entry_count": int(row["entry_count"]),
            "quantity_milliunits": int(row["quantity_milliunits"]),
            "batch_count": int(row["batch_count"]),
        }
        for row in waste_rows
    ]

    versions = db.execute(
        """
        SELECT v.id, v.product_id, p.name AS product, v.version_number,
               v.expected_good_packets, v.status, v.notes, v.review_note,
               substr(v.created_at, 1, 16) AS created_at,
               creator.display_name AS creator,
               reviewer.display_name AS reviewer,
               COUNT(i.id) AS material_count
        FROM bom_versions v
        JOIN products p ON p.id = v.product_id
        JOIN users creator ON creator.id = v.created_by
        LEFT JOIN users reviewer ON reviewer.id = v.reviewed_by
        LEFT JOIN bom_version_items i ON i.bom_version_id = v.id
        GROUP BY v.id
        ORDER BY v.created_at DESC, v.id DESC
        LIMIT 30
        """
    ).fetchall()
    version_records = []
    for version in versions:
        items = db.execute(
            """
            SELECT m.name, m.unit, i.planned_quantity_milliunits,
                   i.unit_cost_paise
            FROM bom_version_items i
            JOIN raw_materials m ON m.id = i.raw_material_id
            WHERE i.bom_version_id = ?
            ORDER BY m.name
            """,
            (version["id"],),
        ).fetchall()
        total_cost = sum(
            (int(item["planned_quantity_milliunits"]) * int(item["unit_cost_paise"]) + 999)
            // 1000
            for item in items
        )
        base_packets = int(version["expected_good_packets"])
        version_records.append(
            {
                "id": int(version["id"]),
                "product_id": int(version["product_id"]),
                "product": version["product"],
                "version_number": int(version["version_number"]),
                "expected_good_packets": base_packets,
                "status": version["status"],
                "notes": version["notes"],
                "review_note": version["review_note"],
                "created_at": version["created_at"],
                "creator": version["creator"],
                "reviewer": version["reviewer"],
                "material_count": int(version["material_count"]),
                "cost_per_packet_paise": total_cost // base_packets,
            }
        )
    return {
        "products": [
            {
                "id": int(row["id"]),
                "sku": row["sku"],
                "name": row["name"],
                "pack_size": row["pack_size"],
            }
            for row in products
        ],
        "bom_catalog": bom_catalog,
        "materials": [
            {
                "id": int(row["id"]),
                "sku": row["sku"],
                "name": row["name"],
                "unit": row["unit"],
                "purchase_price_paise": int(row["purchase_price_paise"]),
                "purchase_price": _format_money(row["purchase_price_paise"]),
            }
            for row in materials
        ],
        "runs": [dict(row) for row in runs],
        "selected_run": (
            _fingerprint(db, selected_id) if selected_id is not None else None
        ),
        "yield_learning": yield_learning,
        "waste_reasons": [
            {"code": key, "label": value} for key, value in WASTE_REASONS.items()
        ],
        "waste_intelligence": waste_intelligence,
        "bom_versions": version_records,
        "today": datetime.now(timezone.utc).date().isoformat(),
    }


def record_production_run(payload, user_id):
    if not isinstance(payload, dict):
        raise ValueError("Production run data must be an object.")
    try:
        client_run_id = str(uuid.UUID(str(payload.get("client_run_id", ""))))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("A valid client run identifier is required for safe submission.") from None
    product_id = _integer(payload.get("product_id"), "Choose a product.", minimum=1)
    expected = _integer(
        payload.get("expected_good_packets"),
        "Expected good packets must be between 1 and 1,000,000.",
        minimum=1,
    )
    good = _integer(
        payload.get("actual_good_packets"),
        "Actual good packets must be between 0 and 1,000,000.",
    )
    damaged = _integer(
        payload.get("damaged_packets", 0),
        "Damaged packets must be between 0 and 1,000,000.",
    )
    labour = _paise(payload.get("labour_cost", 0), "Enter a valid labour cost.")
    utilities = _paise(
        payload.get("utilities_cost", 0), "Enter a valid gas and utilities cost."
    )
    actual_materials = payload.get("materials")
    if not isinstance(actual_materials, list):
        raise ValueError("Enter actual consumption for every active BOM material.")
    normalized_actual = {}
    for entry in actual_materials:
        if not isinstance(entry, dict):
            raise ValueError("Each material consumption value must be valid.")
        material_id = _integer(
            entry.get("material_id"), "Select a valid BOM material.", minimum=1
        )
        if material_id in normalized_actual:
            raise ValueError("Consumption must include each BOM material exactly once.")
        normalized_actual[material_id] = _milliunits(
            entry.get("quantity"),
            "Actual consumption must be a non-negative quantity.",
        )

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    existing = db.execute(
        """
        SELECT s.production_run_id, r.run_number
        FROM production_run_submissions s
        JOIN production_runs r ON r.id = s.production_run_id
        WHERE s.user_id = ? AND s.client_run_id = ?
        """,
        (user_id, client_run_id),
    ).fetchone()
    if existing is not None:
        db.commit()
        return {
            "id": int(existing["production_run_id"]),
            "run_number": existing["run_number"],
            "duplicate": True,
        }
    product = db.execute(
        "SELECT id, name FROM products WHERE id = ? AND active = 1",
        (product_id,),
    ).fetchone()
    if product is None:
        db.rollback()
        raise ValueError("That product is no longer active.")
    try:
        bom, base_packets = _bom_for_product(db, product_id), None
        base_packets = max(int(item["expected_good_packets"]) for item in bom)
        material_map = {int(item["raw_material_id"]): item for item in bom}
        if set(normalized_actual) != set(material_map):
            raise ValueError("Enter actual consumption for every active BOM material.")

        chosen_version = bom[0]["bom_version_id"]
        run_number = (
            f"RUN-{datetime.now(timezone.utc):%Y%m%d-%H%M%S}-"
            f"{uuid.uuid4().hex[:8].upper()}"
        )
        now = datetime.now(timezone.utc).isoformat()
        cursor = db.execute(
            """
            INSERT INTO production_runs (
                run_number, product_id, bom_version_id, expected_good_packets,
                actual_good_packets, damaged_packets, labour_cost_paise,
                utilities_cost_paise, supervisor_id, produced_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_number,
                product_id,
                chosen_version,
                expected,
                good,
                damaged,
                labour,
                utilities,
                user_id,
                now,
            ),
        )
        run_id = cursor.lastrowid
        for material_id, item in material_map.items():
            planned = _scaled_quantity(
                item["planned_quantity_milliunits"],
                expected,
                int(item["expected_good_packets"]),
            )
            actual = normalized_actual[material_id]
            unit_cost = int(item["purchase_price_paise"])
            db.execute(
                """
                INSERT INTO production_consumption (
                    production_run_id, raw_material_id,
                    planned_quantity_milliunits, actual_quantity_milliunits,
                    unit_cost_paise
                )
                VALUES (?, ?, ?, ?, ?)
                """,
                (run_id, material_id, planned, actual, unit_cost),
            )
            if actual:
                allocate_from_expiring_lots(
                    db,
                    material_id,
                    actual,
                    run_id,
                    user_id,
                    now,
                )
                db.execute(
                    """
                    INSERT INTO material_stock_ledger (
                        raw_material_id, quantity_milliunits, source_type,
                        source_id, notes, created_by, created_at
                    )
                    VALUES (?, ?, 'production', ?, ?, ?, ?)
                    """,
                    (
                        material_id,
                        -actual,
                        run_id,
                        f"Consumption for {run_number}",
                        user_id,
                        now,
                    ),
                )
        if good:
            db.execute(
                """
                INSERT INTO finished_goods_stock_ledger (
                    product_id, quantity_packets, source_type, source_id,
                    notes, created_by, created_at
                )
                VALUES (?, ?, 'production', ?, ?, ?, ?)
                """,
                (
                    product_id,
                    good,
                    run_id,
                    f"Good output from {run_number}",
                    user_id,
                    now,
                ),
            )
        record_audit_event(
            db,
            user_id,
            "production.run_recorded",
            "production_run",
            run_id,
            {
                "run_number": run_number,
                "product_id": product_id,
                "expected_good_packets": expected,
                "actual_good_packets": good,
                "damaged_packets": damaged,
                "bom_version_id": chosen_version,
            },
        )
        db.execute(
            """
            INSERT INTO production_run_submissions (
                user_id, client_run_id, production_run_id, submitted_at
            )
            VALUES (?, ?, ?, ?)
            """,
            (user_id, client_run_id, run_id, now),
        )
        db.commit()
        return {"id": run_id, "run_number": run_number, "duplicate": False}
    except (ValueError, sqlite3.IntegrityError):
        db.rollback()
        raise


def record_waste_reason(payload, user_id):
    if not isinstance(payload, dict):
        raise ValueError("Waste record data must be an object.")
    run_id = _integer(payload.get("production_run_id"), "Choose a batch.", minimum=1)
    material_value = payload.get("raw_material_id")
    material_id = (
        _integer(material_value, "Choose a valid material.", minimum=1)
        if material_value not in (None, "")
        else None
    )
    reason = str(payload.get("reason_code", ""))
    if reason not in WASTE_REASONS:
        raise ValueError("Choose a waste reason from the list.")
    quantity = _milliunits(
        payload.get("quantity", 0),
        "Waste quantity must be non-negative.",
        allow_zero=True,
    )
    if quantity and material_id is None:
        raise ValueError("Select the related material when entering a waste quantity.")
    notes = str(payload.get("notes", "")).strip()
    if len(notes) > 500:
        raise ValueError("Waste notes must be 500 characters or fewer.")

    db = get_db()
    run = db.execute(
        "SELECT id, run_number FROM production_runs WHERE id = ?", (run_id,)
    ).fetchone()
    if run is None:
        raise ValueError("That production batch does not exist.")
    if material_id is not None:
        allowed = db.execute(
            """
            SELECT 1 FROM production_consumption
            WHERE production_run_id = ? AND raw_material_id = ?
            """,
            (run_id, material_id),
        ).fetchone()
        if allowed is None:
            raise ValueError("Select a material consumed in this batch.")
    now = datetime.now(timezone.utc).isoformat()
    cursor = db.execute(
        """
        INSERT INTO production_waste_reasons (
            production_run_id, raw_material_id, reason_code,
            quantity_milliunits, notes, recorded_by, recorded_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (run_id, material_id, reason, quantity, notes, user_id, now),
    )
    record_audit_event(
        db,
        user_id,
        "production.waste_reason_recorded",
        "production_waste_reason",
        cursor.lastrowid,
        {
            "run_number": run["run_number"],
            "reason_code": reason,
            "raw_material_id": material_id,
            "quantity_milliunits": quantity,
        },
    )
    db.commit()
    return cursor.lastrowid


def create_bom_version(payload, user_id):
    if not isinstance(payload, dict):
        raise ValueError("Recipe version data must be an object.")
    product_id = _integer(payload.get("product_id"), "Choose a product.", minimum=1)
    expected = _integer(
        payload.get("expected_good_packets"),
        "BOM expected output must be from 1 to 1,000,000 packets.",
        minimum=1,
    )
    notes = str(payload.get("notes", "")).strip()
    if len(notes) > 500:
        raise ValueError("Recipe notes must be 500 characters or fewer.")
    submitted = payload.get("materials")
    if not isinstance(submitted, list) or not submitted:
        raise ValueError("Add at least one active raw material to the recipe.")

    normalized = {}
    for entry in submitted:
        if not isinstance(entry, dict):
            raise ValueError("Each recipe material must be valid.")
        material_id = _integer(
            entry.get("material_id"), "Select a valid raw material.", minimum=1
        )
        quantity = _milliunits(
            entry.get("quantity"),
            "Recipe material quantity must be greater than zero.",
            allow_zero=False,
        )
        if material_id in normalized:
            raise ValueError("Each raw material can appear only once in a recipe.")
        normalized[material_id] = quantity

    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    product = db.execute(
        "SELECT id FROM products WHERE id = ? AND active = 1", (product_id,)
    ).fetchone()
    if product is None:
        db.rollback()
        raise ValueError("That product is no longer active.")
    materials = {}
    for material_id, quantity in normalized.items():
        material = db.execute(
            """
            SELECT id, purchase_price_paise FROM raw_materials
            WHERE id = ? AND active = 1
            """,
            (material_id,),
        ).fetchone()
        if material is None:
            db.rollback()
            raise ValueError("A selected raw material is no longer active.")
        materials[material_id] = (quantity, int(material["purchase_price_paise"]))
    last_version = db.execute(
        "SELECT COALESCE(MAX(version_number), 0) FROM bom_versions WHERE product_id = ?",
        (product_id,),
    ).fetchone()[0]
    now = datetime.now(timezone.utc).isoformat()
    cursor = db.execute(
        """
        INSERT INTO bom_versions (
            product_id, version_number, expected_good_packets, status,
            notes, created_by, created_at
        )
        VALUES (?, ?, ?, 'draft', ?, ?, ?)
        """,
        (product_id, int(last_version) + 1, expected, notes, user_id, now),
    )
    version_id = cursor.lastrowid
    db.executemany(
        """
        INSERT INTO bom_version_items (
            bom_version_id, raw_material_id,
            planned_quantity_milliunits, unit_cost_paise
        )
        VALUES (?, ?, ?, ?)
        """,
        [
            (version_id, material_id, quantity, unit_cost)
            for material_id, (quantity, unit_cost) in materials.items()
        ],
    )
    record_audit_event(
        db,
        user_id,
        "production.bom_version_created",
        "bom_version",
        version_id,
        {
            "product_id": product_id,
            "version_number": int(last_version) + 1,
            "expected_good_packets": expected,
            "material_count": len(materials),
            "status": "draft",
        },
    )
    db.commit()
    return version_id


def review_bom_version(version_id, reviewer_id, decision, review_note=""):
    version_id = _integer(version_id, "The recipe version is invalid.", minimum=1)
    if decision not in ("approve", "reject"):
        raise ValueError("Choose approve or reject.")
    note = str(review_note or "").strip()
    if len(note) > 500:
        raise ValueError("Review notes must be 500 characters or fewer.")
    db = get_db()
    db.execute("BEGIN IMMEDIATE")
    version = db.execute(
        """
        SELECT id, product_id, version_number, created_by, status
        FROM bom_versions
        WHERE id = ?
        """,
        (version_id,),
    ).fetchone()
    if version is None or version["status"] != "draft":
        db.rollback()
        raise ValueError("Only a pending recipe version can be reviewed.")
    if int(version["created_by"]) == int(reviewer_id):
        db.rollback()
        raise ValueError("A different authorized user must review this recipe version.")
    if decision == "approve":
        item_count = db.execute(
            "SELECT COUNT(*) FROM bom_version_items WHERE bom_version_id = ?",
            (version_id,),
        ).fetchone()[0]
        if not item_count:
            db.rollback()
            raise ValueError("A recipe with no materials cannot be approved.")
    status = "approved" if decision == "approve" else "rejected"
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        """
        UPDATE bom_versions
        SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ?
        WHERE id = ? AND status = 'draft'
        """,
        (status, reviewer_id, now, note, version_id),
    )
    record_audit_event(
        db,
        reviewer_id,
        f"production.bom_version_{status}",
        "bom_version",
        version_id,
        {
            "product_id": version["product_id"],
            "version_number": version["version_number"],
            "review_note": note,
        },
    )
    db.commit()
    return status

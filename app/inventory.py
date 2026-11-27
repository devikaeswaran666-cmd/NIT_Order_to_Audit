import sqlite3

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user

from app.auth import role_required
from app.inventory_intelligence import (
    COUNT_ROLES,
    RECEIPT_ROLES,
    REVIEW_ROLES,
    create_stock_count,
    get_inventory_workspace,
    receive_material_lot,
    review_stock_count,
)

inventory_bp = Blueprint("inventory", __name__, url_prefix="/inventory")
VIEW_ROLES = (
    "factory_admin",
    "production_supervisor",
    "accountant_auditor",
    "owner",
)


@inventory_bp.get("/intelligence")
@role_required(*VIEW_ROLES)
def intelligence():
    return render_template(
        "inventory/intelligence.html",
        page_title="Inventory intelligence",
        workspace=get_inventory_workspace(),
        can_receive=current_user.role in RECEIPT_ROLES,
        can_count=current_user.role in COUNT_ROLES,
        can_review=current_user.role in REVIEW_ROLES,
    )


@inventory_bp.post("/api/lots")
@role_required(*RECEIPT_ROLES)
def receive_lot():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Purchase receipt data must be a JSON object."}), 400
    try:
        lot_id = receive_material_lot(payload, current_user.id)
    except ValueError as error:
        from app.db import get_db

        get_db().rollback()
        return jsonify({"error": str(error)}), 400
    except sqlite3.IntegrityError as error:
        from app.db import get_db

        get_db().rollback()
        if "UNIQUE constraint failed" in str(error):
            message = "That purchase reference or supplier lot number is already recorded."
        else:
            message = f"Receipt could not be saved: {error}"
        return jsonify({"error": message}), 400
    return jsonify({"id": lot_id}), 201


@inventory_bp.post("/api/stock-counts")
@role_required(*COUNT_ROLES)
def add_stock_count():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Stock count data must be a JSON object."}), 400
    try:
        count_id = create_stock_count(payload, current_user.id)
    except ValueError as error:
        from app.db import get_db

        get_db().rollback()
        return jsonify({"error": str(error)}), 400
    return jsonify({"id": count_id, "status": "pending"}), 201


@inventory_bp.post("/api/stock-counts/<int:count_id>/review")
@role_required(*REVIEW_ROLES)
def approve_stock_count(count_id):
    try:
        status = review_stock_count(count_id, current_user.id)
    except ValueError as error:
        from app.db import get_db

        get_db().rollback()
        return jsonify({"error": str(error)}), 400
    except sqlite3.IntegrityError as error:
        from app.db import get_db

        get_db().rollback()
        if "Insufficient" in str(error):
            return jsonify(
                {"error": "Adjustment would create negative stock. Recount before approval."}
            ), 400
        raise
    return jsonify({"id": count_id, "status": status}), 200

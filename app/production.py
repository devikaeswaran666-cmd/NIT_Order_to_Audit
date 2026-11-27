import sqlite3

from flask import Blueprint, jsonify, render_template, request
from flask_login import current_user

from app.auth import role_required
from app.production_intelligence import (
    compare_production_plans,
    create_bom_version,
    get_production_workspace,
    record_production_run,
    record_waste_reason,
    review_bom_version,
    simulate_bom,
)

production_bp = Blueprint("production", __name__, url_prefix="/production")
VIEW_ROLES = (
    "factory_admin",
    "production_supervisor",
    "accountant_auditor",
    "owner",
)
RUN_ROLES = ("production_supervisor",)
REVIEW_ROLES = ("factory_admin", "owner")


@production_bp.get("/intelligence")
@role_required(*VIEW_ROLES)
def intelligence():
    return render_template(
        "production/intelligence.html",
        page_title="Production intelligence",
        workspace=get_production_workspace(request.args.get("run")),
        can_record_runs=current_user.role in RUN_ROLES,
        can_manage_bom=current_user.role in RUN_ROLES,
        can_review_bom=current_user.role in REVIEW_ROLES,
        read_only=current_user.role == "accountant_auditor",
    )


@production_bp.post("/api/bom-simulation")
@role_required(*VIEW_ROLES)
def bom_simulation():
    payload = request.get_json(silent=True) or {}
    try:
        result = simulate_bom(
            payload.get("product_id"),
            payload.get("target_packets"),
        )
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify(result)


@production_bp.post("/api/decision-lab")
@role_required(*VIEW_ROLES)
def decision_lab():
    payload = request.get_json(silent=True) or {}
    try:
        result = compare_production_plans(
            payload.get("product_id"),
            payload.get("scenarios"),
        )
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify(result)


@production_bp.post("/api/runs")
@role_required(*RUN_ROLES)
def create_run():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Production run data must be a JSON object."}), 400
    try:
        result = record_production_run(payload, current_user.id)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    except sqlite3.Error:
        from app.db import get_db

        get_db().rollback()
        raise
    return jsonify(result), 200 if result["duplicate"] else 201


@production_bp.post("/api/waste-reasons")
@role_required(*RUN_ROLES)
def add_waste_reason():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Waste record data must be a JSON object."}), 400
    try:
        record_id = record_waste_reason(payload, current_user.id)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify({"id": record_id}), 201


@production_bp.post("/api/bom-versions")
@role_required(*RUN_ROLES)
def add_bom_version():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "Recipe version data must be a JSON object."}), 400
    try:
        version_id = create_bom_version(payload, current_user.id)
    except ValueError as error:
        from app.db import get_db

        get_db().rollback()
        return jsonify({"error": str(error)}), 400
    except sqlite3.Error:
        from app.db import get_db

        get_db().rollback()
        raise
    return jsonify({"id": version_id, "status": "draft"}), 201


@production_bp.post("/api/bom-versions/<int:version_id>/review")
@role_required(*REVIEW_ROLES)
def review_version(version_id):
    payload = request.get_json(silent=True) or {}
    try:
        status = review_bom_version(
            version_id,
            current_user.id,
            payload.get("decision"),
            payload.get("review_note", ""),
        )
    except ValueError as error:
        from app.db import get_db

        get_db().rollback()
        return jsonify({"error": str(error)}), 400
    return jsonify({"id": version_id, "status": status}), 200

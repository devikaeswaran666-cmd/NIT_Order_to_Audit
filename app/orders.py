from flask import (
    Blueprint,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required

from app.auth import role_required
from app.order_intelligence import (
    add_production_plan,
    calculate_order_impact,
    cancel_production_plan,
    get_order_intelligence_workspace,
    sync_offline_order,
)

orders_bp = Blueprint("orders", __name__, url_prefix="/orders")
PLAN_ROLES = ("factory_admin", "production_supervisor", "owner")
IMPACT_ROLES = (
    "salesman",
    "factory_admin",
    "production_supervisor",
    "accountant_auditor",
    "owner",
)


@orders_bp.get("/intelligence")
@role_required(*IMPACT_ROLES)
def intelligence():
    return render_template(
        "orders/intelligence.html",
        page_title="Order intelligence",
        workspace=get_order_intelligence_workspace(),
        can_manage_plans=current_user.role in PLAN_ROLES,
        vault_user_id=current_user.id,
    )


@orders_bp.post("/intelligence/api/impact")
@role_required(*IMPACT_ROLES)
def impact():
    payload = request.get_json(silent=True) or {}
    try:
        result = calculate_order_impact(
            payload.get("product_id"),
            payload.get("customer_id"),
            payload.get("quantity_packets"),
            payload.get("requested_by"),
        )
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify(result)


@orders_bp.post("/api/offline-vault/sync")
@role_required("salesman")
def sync_offline_vault():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify({"error": "The saved order request must be a JSON object."}), 400
    try:
        result = sync_offline_order(current_user.id, payload)
    except ValueError as error:
        return jsonify({"error": str(error)}), 400
    return jsonify(result), 200 if result["duplicate"] else 201


@orders_bp.post("/intelligence/plans")
@role_required(*PLAN_ROLES)
def create_plan():
    try:
        plan_id = add_production_plan(
            request.form.get("product_id"),
            request.form.get("planned_packets"),
            request.form.get("planned_for"),
            current_user.id,
        )
    except ValueError as error:
        flash(str(error), "danger")
        return redirect(url_for("orders.intelligence"))
    flash(f"Production plan #{plan_id} was saved for promise calculations.", "success")
    return redirect(url_for("orders.intelligence"))


@orders_bp.post("/intelligence/plans/<int:plan_id>/cancel")
@role_required(*PLAN_ROLES)
def cancel_plan(plan_id):
    try:
        cancel_production_plan(plan_id, current_user.id)
    except ValueError as error:
        flash(str(error), "danger")
    else:
        flash("The production plan was cancelled and is no longer counted.", "info")
    return redirect(url_for("orders.intelligence"))


@orders_bp.app_context_processor
def inject_order_intelligence_helpers():
    return {"gst_state": current_app.config.get("GST_STATE", "Tamil Nadu")}

from flask import Blueprint, render_template, request

from app.auth import role_required
from app.finance_intelligence import get_finance_workspace

finance_bp = Blueprint("finance", __name__, url_prefix="/finance")
FINANCE_ROLES = ("factory_admin", "accountant_auditor", "owner")


@finance_bp.get("/intelligence")
@role_required(*FINANCE_ROLES)
def intelligence():
    return render_template(
        "finance/intelligence.html",
        page_title="Finance & audit intelligence",
        workspace=get_finance_workspace(request.args.get("order")),
        read_only=True,
    )

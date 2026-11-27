import sqlite3
from datetime import datetime, timezone
from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import current_user
from flask_wtf import FlaskForm
from wtforms import DecimalField, StringField, SubmitField
from wtforms.validators import DataRequired, InputRequired, Length, NumberRange, Regexp

from app.auth import role_required
from app.db import get_db, record_audit_event

products_bp = Blueprint("products", __name__, url_prefix="/products")
CATALOG_ROLES = ("factory_admin", "owner")


class ProductForm(FlaskForm):
    sku = StringField(
        "SKU",
        filters=[lambda value: value.strip().upper() if value else value],
        validators=[
            DataRequired(),
            Length(max=40),
            Regexp(
                r"^[A-Z0-9][A-Z0-9._/-]*$",
                message="Use letters, numbers, dots, underscores, slashes, or hyphens.",
            ),
        ],
    )
    name = StringField(
        "Product name",
        filters=[lambda value: value.strip() if value else value],
        validators=[DataRequired(), Length(max=120)],
    )
    pack_size = StringField(
        "Pack size",
        filters=[lambda value: value.strip() if value else value],
        validators=[DataRequired(), Length(max=40)],
    )
    selling_price = DecimalField(
        "Selling price (₹)",
        places=2,
        render_kw={"min": "0", "step": "0.01"},
        validators=[InputRequired(), NumberRange(min=Decimal("0"))],
    )
    gst_rate = DecimalField(
        "GST rate (%)",
        places=2,
        render_kw={"min": "0", "max": "100", "step": "0.01"},
        validators=[
            InputRequired(),
            NumberRange(min=Decimal("0"), max=Decimal("100")),
        ],
    )
    submit = SubmitField("Add product")


@products_bp.route("/", methods=["GET", "POST"])
@role_required(*CATALOG_ROLES)
def manage():
    form = ProductForm()
    if form.validate_on_submit():
        db = get_db()
        try:
            cursor = db.execute(
                """
                INSERT INTO products
                    (sku, name, pack_size, selling_price_paise,
                     gst_rate_basis_points, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    form.sku.data,
                    form.name.data,
                    form.pack_size.data,
                    int(form.selling_price.data * 100),
                    int(form.gst_rate.data * 100),
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
            record_audit_event(
                db,
                current_user.id,
                "catalog.product_created",
                "product",
                cursor.lastrowid,
                {"sku": form.sku.data, "name": form.name.data},
            )
            db.commit()
        except sqlite3.IntegrityError as error:
            db.rollback()
            if "products.sku" not in str(error):
                raise
            form.sku.errors.append("That SKU is already in use.")
        else:
            flash(f"{form.name.data} was added to the product catalog.", "success")
            return redirect(url_for("products.manage"))

    product_rows = get_db().execute(
        """
        SELECT sku, name, pack_size, selling_price_paise,
               gst_rate_basis_points
        FROM products
        ORDER BY active DESC, name COLLATE NOCASE
        """
    ).fetchall()
    return render_template(
        "products/manage.html",
        page_title="Product catalog",
        form=form,
        products=product_rows,
    )

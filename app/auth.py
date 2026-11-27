from functools import wraps

from flask import Blueprint, flash, redirect, render_template, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from flask_wtf import FlaskForm
from wtforms import BooleanField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, Length
from werkzeug.security import check_password_hash

from app.db import get_db, get_password_hash, get_user_by_username, record_audit_event

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")

ROLE_LABELS = {
    "salesman": "Salesman",
    "factory_admin": "Factory Admin",
    "production_supervisor": "Production Supervisor",
    "accountant_auditor": "Accountant / Auditor",
    "owner": "Owner",
}


class LoginForm(FlaskForm):
    username = StringField(
        "Username",
        validators=[DataRequired(), Length(max=80)],
        render_kw={"autocomplete": "username", "autofocus": True},
    )
    password = PasswordField(
        "Password",
        validators=[DataRequired(), Length(max=256)],
        render_kw={"autocomplete": "current-password"},
    )
    remember = BooleanField("Keep me signed in")
    submit = SubmitField("Sign in")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("dashboard"))

    form = LoginForm()
    if form.validate_on_submit():
        username = form.username.data.strip()
        user = get_user_by_username(username)
        password_hash = get_password_hash(username)
        password_valid = password_hash is not None and check_password_hash(
            password_hash, form.password.data
        )

        if user is not None and user.is_active and password_valid:
            db = get_db()
            record_audit_event(
                db, user.id, "auth.login_succeeded", "user", user.id
            )
            db.commit()
            session.clear()
            login_user(user, remember=form.remember.data)
            flash(f"Welcome back, {user.display_name}.", "success")
            return redirect(url_for("dashboard"))

        db = get_db()
        record_audit_event(
            db,
            user.id if user is not None else None,
            "auth.login_failed",
            "user",
            user.id if user is not None else None,
            {"username": username},
        )
        db.commit()
        flash("The username or password was not correct.", "danger")

    return render_template("auth/login.html", form=form, page_title="Sign in")


@auth_bp.post("/logout")
@login_required
def logout():
    db = get_db()
    record_audit_event(
        db, current_user.id, "auth.logout", "user", current_user.id
    )
    db.commit()
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))


def role_required(*allowed_roles):
    allowed = frozenset(allowed_roles)

    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in allowed:
                from flask import abort

                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator

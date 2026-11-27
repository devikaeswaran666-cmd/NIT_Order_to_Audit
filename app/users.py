from datetime import datetime, timezone

from flask import Blueprint, abort, flash, redirect, render_template, url_for
from flask_login import current_user, login_required
from flask_wtf import FlaskForm
from wtforms import PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, Length
from werkzeug.security import check_password_hash, generate_password_hash

from app.db import get_db, get_password_hash, record_audit_event

users_bp = Blueprint("users", __name__)


class ProfileDetailsForm(FlaskForm):
    display_name = StringField(
        "Display name",
        filters=[str.strip],
        validators=[DataRequired(), Length(min=2, max=80)],
    )
    submit = SubmitField("Save profile")


class PasswordChangeForm(FlaskForm):
    current_password = PasswordField(
        "Current password",
        validators=[DataRequired(), Length(max=256)],
        render_kw={"autocomplete": "current-password"},
    )
    new_password = PasswordField(
        "New password",
        validators=[DataRequired(), Length(min=12, max=256)],
        render_kw={"autocomplete": "new-password"},
    )
    confirm_password = PasswordField(
        "Confirm new password",
        validators=[
            DataRequired(),
            EqualTo("new_password", message="The new passwords must match."),
        ],
        render_kw={"autocomplete": "new-password"},
    )
    submit = SubmitField("Update password")


@users_bp.get("/profile")
@login_required
def profile():
    db = get_db()
    user_row = db.execute(
        """
        SELECT username, role, active, created_at, updated_at
        FROM users
        WHERE id = ?
        """,
        (current_user.id,),
    ).fetchone()
    if user_row is None:
        abort(404)

    details_form = ProfileDetailsForm(display_name=current_user.display_name)
    password_form = PasswordChangeForm()
    return render_template(
        "users/profile.html",
        page_title="My profile",
        user_record=user_row,
        details_form=details_form,
        password_form=password_form,
    )


@users_bp.post("/profile/details")
@login_required
def update_profile_details():
    form = ProfileDetailsForm()
    if not form.validate_on_submit():
        flash("Enter a display name between 2 and 80 characters.", "danger")
        return redirect(url_for("users.profile"))

    new_name = form.display_name.data
    old_name = current_user.display_name
    if new_name == old_name:
        flash("Your display name is already up to date.", "info")
        return redirect(url_for("users.profile"))

    db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE users SET display_name = ?, updated_at = ? WHERE id = ? AND active = 1",
        (new_name, now, current_user.id),
    )
    record_audit_event(
        db,
        current_user.id,
        "user.profile_updated",
        "user",
        current_user.id,
        {"field": "display_name"},
    )
    db.commit()
    current_user.display_name = new_name
    flash("Your profile name was updated.", "success")
    return redirect(url_for("users.profile"))


@users_bp.post("/profile/password")
@login_required
def update_password():
    form = PasswordChangeForm()
    if not form.validate_on_submit():
        flash(
            "Choose a password with at least 12 characters and confirm it correctly.",
            "danger",
        )
        return redirect(url_for("users.profile"))

    password_hash = get_password_hash(current_user.username)
    if password_hash is None or not check_password_hash(
        password_hash, form.current_password.data
    ):
        flash("Your current password was not correct.", "danger")
        return redirect(url_for("users.profile"))

    if check_password_hash(password_hash, form.new_password.data):
        flash("Choose a new password different from your current password.", "warning")
        return redirect(url_for("users.profile"))

    db = get_db()
    now = datetime.now(timezone.utc).isoformat()
    db.execute(
        "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ? AND active = 1",
        (generate_password_hash(form.new_password.data), now, current_user.id),
    )
    record_audit_event(
        db, current_user.id, "user.password_changed", "user", current_user.id
    )
    db.commit()
    flash("Your password was changed successfully.", "success")
    return redirect(url_for("users.profile"))

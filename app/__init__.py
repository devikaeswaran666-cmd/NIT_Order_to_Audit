import os

import click
from flask import Flask, render_template
from flask_login import LoginManager, current_user, login_required

from app.db import get_user_by_id, init_app as init_db_app, init_db

login_manager = LoginManager()


def create_app(test_config=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-only-change-me"),
        DATABASE=os.path.join(app.instance_path, "order_audit.sqlite3"),
        DEMO_PASSWORD=os.environ.get("DEMO_PASSWORD", "ChangeMe123!"),
        GST_STATE=os.environ.get("GST_STATE", "Tamil Nadu"),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower()
        == "true",
        REMEMBER_COOKIE_HTTPONLY=True,
        REMEMBER_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower()
        == "true",
    )

    if test_config:
        app.config.update(test_config)

    os.makedirs(app.instance_path, exist_ok=True)

    from flask_wtf.csrf import CSRFProtect

    csrf = CSRFProtect()
    csrf.init_app(app)

    init_db_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to continue."
    login_manager.login_message_category = "warning"

    from app.auth import auth_bp
    from app.finance import finance_bp
    from app.inventory import inventory_bp
    from app.orders import orders_bp
    from app.products import products_bp
    from app.production import production_bp
    from app.users import users_bp
    from app.workspace_hub import workspace_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(finance_bp)
    app.register_blueprint(inventory_bp)
    app.register_blueprint(orders_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(production_bp)
    app.register_blueprint(users_bp)
    app.register_blueprint(workspace_bp)

    @app.get("/")
    def index():
        from flask import redirect, url_for
        from flask_login import current_user

        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))
        return redirect(url_for("auth.login"))

    @app.get("/dashboard")
    @login_required
    def dashboard():
        from app.factory_lab import FACTORY_CHALLENGES
        from app.dashboard_data import get_dashboard_data

        return render_template(
            "dashboard.html",
            page_title="Workspace",
            factory_challenges=FACTORY_CHALLENGES,
            dashboard_data=get_dashboard_data(current_user.role, current_user.id),
        )

    @app.context_processor
    def inject_template_helpers():
        from flask_wtf.csrf import generate_csrf

        from app.auth import ROLE_LABELS

        return {"role_labels": ROLE_LABELS, "csrf_token": generate_csrf}

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html", page_title="Access denied"), 403

    @app.cli.command("init-db")
    def init_db_command():
        """Create the database tables and add demo login accounts."""
        init_db()
        click.echo("Database is ready. Existing records were left unchanged.")

    # Create the schema and demo accounts on first run; the operation is repeatable.
    with app.app_context():
        init_db()

    return app


@login_manager.user_loader
def load_user(user_id):
    return get_user_by_id(user_id)

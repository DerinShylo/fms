from flask import Flask
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager
from config import config_by_name  # ✅ no "src." here

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "login"


def create_app(config_name="development"):
    app = Flask(__name__)
    app.config.from_object(config_by_name[config_name])

    db.init_app(app)
    login_manager.init_app(app)

    # Import & register blueprints (done *inside* to avoid circular import)
    from routes import routes
    app.register_blueprint(routes)

    # ✅ Automatically create tables + default users on startup
    with app.app_context():
        db.create_all()
        from models import create_default_users
        create_default_users()

    return app

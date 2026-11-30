import logging
import threading

from flask import Flask

from background.event_dispatcher import start_event_dispatcher
from background.point_process import start_point_workers
from datas.init import initialize_database
from listener import run_tikfinity_listener
from routes.alert_routes import alert_bp
from routes.auth_routes import auth_bp
from routes.dashboard_routes import dashboard_bp
from routes.gift_routes import gift_bp
from routes.hud_routes import hud_bp
from routes.member_routes import member_bp
from routes.news_routes import news_bp
from routes.overlay_routes import overlay_bp
from routes.saweria_routes import saweria_bp
from utils.config import SECRET_KEY
from utils.extensions import socketio


def configure_logging():
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    logging.getLogger("engineio").setLevel(logging.ERROR)
    logging.getLogger("socketio").setLevel(logging.ERROR)


def create_app(init_db=True):
    if init_db:
        initialize_database()

    application = Flask(__name__, template_folder="templates")
    application.secret_key = SECRET_KEY

    application.register_blueprint(saweria_bp)
    application.register_blueprint(auth_bp)
    application.register_blueprint(dashboard_bp)
    application.register_blueprint(alert_bp)
    application.register_blueprint(member_bp)
    application.register_blueprint(gift_bp)
    application.register_blueprint(hud_bp)
    application.register_blueprint(overlay_bp)
    application.register_blueprint(news_bp)

    socketio.init_app(application)
    return application


app = create_app(init_db=True)


if __name__ == "__main__":
    configure_logging()
    start_event_dispatcher()
    start_point_workers()

    listener_thread = threading.Thread(
        target=run_tikfinity_listener,
        args=(socketio,),
        name="tikfinity-listener",
        daemon=True,
    )
    listener_thread.start()

    socketio.run(app, host="0.0.0.0", port=5000, debug=False)

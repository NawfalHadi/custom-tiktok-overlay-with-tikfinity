import logging
import threading

from flask import Flask

from background.event_dispatcher import start_event_dispatcher
from background.point_process import start_point_workers
from datas.init import initialize_database
from listener import run_tikfinity_listener
from routes.auth_routes import auth_bp
from routes.controls_routes import controls_bp
from routes.overlay_routes import overlay_bp
from routes.webhook_routes import webhook_bp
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

    application.register_blueprint(auth_bp)
    application.register_blueprint(controls_bp)
    application.register_blueprint(overlay_bp)
    application.register_blueprint(webhook_bp)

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

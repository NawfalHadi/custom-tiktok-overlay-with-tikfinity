import logging
import os
import sys
import threading

# In PyInstaller windowed mode (console=False), sys.stdout/sys.stderr are None.
# Redirect them to os.devnull so Werkzeug/Click/print calls never crash.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from flask import Flask

from background.event_dispatcher import start_event_dispatcher
from background.point_process import start_point_workers
from datas.init import initialize_database
from listener import TikTokListenerController
from routes.auth_routes import auth_bp
from routes.controls_routes import controls_bp
from routes.overlay_routes import overlay_bp
from routes.webhook_routes import webhook_bp
from utils.config import BUNDLE_DIR, SECRET_KEY
from utils.extensions import socketio

logger = logging.getLogger(__name__)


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

    application = Flask(
        __name__,
        template_folder=str(BUNDLE_DIR / "templates"),
        static_folder=str(BUNDLE_DIR / "static"),
    )
    application.secret_key = SECRET_KEY

    application.register_blueprint(auth_bp)
    application.register_blueprint(controls_bp)
    application.register_blueprint(overlay_bp)
    application.register_blueprint(webhook_bp)

    socketio.init_app(application)
    return application


app = create_app(init_db=True)


_backend_lock = threading.Lock()
_backend_started = False


def _run_server():
    logger.info("Starting Flask + Socket.IO server on http://localhost:5000")
    socketio.run(
        app,
        host="0.0.0.0",
        port=5000,
        debug=False,
        use_reloader=False,
        allow_unsafe_werkzeug=True,
    )


def start_backend_services():
    """Start event dispatcher, point workers, and Flask + Socket.IO server once."""
    global _backend_started
    with _backend_lock:
        if _backend_started:
            return False
        start_event_dispatcher()
        start_point_workers()
        server_thread = threading.Thread(
            target=_run_server,
            name="flask-socketio-server",
            daemon=True,
        )
        server_thread.start()
        _backend_started = True
        return True


def main():
    configure_logging()
    headless = "--headless" in sys.argv
    controller = TikTokListenerController(socketio)

    if headless:
        start_event_dispatcher()
        start_point_workers()
        controller.start()
        _run_server()
        return

    try:
        from ui.launcher import LauncherUI
    except Exception as exc:
        logger.warning("Desktop UI unavailable (%s); falling back to headless mode.", exc)
        start_event_dispatcher()
        start_point_workers()
        controller.start()
        _run_server()
        return

    # Only run the UI on launch; server & listener start when START is clicked
    ui = LauncherUI(
        controller,
        server_url="http://localhost:5000",
        on_start_server=start_backend_services,
    )
    logger.info("Control Center ready — click START to launch the web server and TikTok LIVE listener.")
    ui.run()


if __name__ == "__main__":
    main()

from flask_socketio import SocketIO

from utils.config import CORS_ALLOWED_ORIGINS

# Created without an app. main.py attaches it with socketio.init_app(app).
socketio = SocketIO(
    cors_allowed_origins=CORS_ALLOWED_ORIGINS,
    async_mode="threading",
    transports=["websocket", "polling"],
    logger=False,
    engineio_logger=False,
)

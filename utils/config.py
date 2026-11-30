import logging
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

# Project root: utils/config.py -> two levels up
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = BASE_DIR / "datas" / "viewers.db"
BIN_DIR = BASE_DIR / "bin"

SERVER_URL = os.environ.get("SERVER_URL", "http://127.0.0.1:5000")

def _parse_int_env(name, default, minimum=1):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return max(minimum, int(raw))
    except ValueError:
        return default


# TikTokLive (isaackogan/TikTokLive) settings
TIKTOK_UNIQUE_ID = os.environ.get("TIKTOK_UNIQUE_ID", "@buergerteriyaki").strip()
SIGN_API_KEY = (
    os.environ.get("SIGN_API_KEY")
    or os.environ.get("EULER_SIGN_API_KEY")
    or ""
).strip()
OFFLINE_POLL_INTERVAL = _parse_int_env("TIKTOK_OFFLINE_POLL_INTERVAL", default=25, minimum=5)
RECONNECT_DELAY = 5  # seconds

# Security & environment flags
_env_secret = os.environ.get("FLASK_SECRET_KEY", "").strip()
if _env_secret:
    SECRET_KEY = _env_secret
else:
    SECRET_KEY = secrets.token_hex(32)
    logging.getLogger(__name__).warning(
        "FLASK_SECRET_KEY is not set in environment/.env; generated an ephemeral key "
        "(sessions will reset on restart). Set FLASK_SECRET_KEY in .env for persistence."
    )

SAWERIA_STREAM_KEY = os.environ.get("SAWERIA_STREAM_KEY", "").strip()
ENABLE_DEV_TOOLS = os.environ.get("ENABLE_DEV_TOOLS", "0").strip().lower() in ("1", "true", "yes")
CORS_ALLOWED_ORIGINS = os.environ.get("CORS_ALLOWED_ORIGINS", "*")

# Gift IDs & streaks
MEMBER_GIFT_ID = 7934
STREAK_TARGET_COINS = 5
STREAK_WINDOW = 5.0  # seconds

# Points
COIN_TO_POINT_MULTIPLIER = 50
MEMBER_POINT_MULTIPLIER = 1.2

# Chat anti-spam
CHAT_POINT_REWARD = 50
COOLDOWN_SECONDS = 30.0
MIN_MESSAGE_LENGTH = 3

# Daily check-in
DAILY_POINT_REWARD = 250

# Watch time (passive points)
WATCH_TIME_INTERVAL = 300   # 5 minutes
LEADERBOARD_INTERVAL = 120  # 2 minutes
WATCH_TIME_REWARD = 20
ACTIVITY_TIMEOUT = 900      # 15 minutes

# Cooldowns & Auth TTL
USER_COOLDOWN = 10
PENDING_REGISTRATION_TTL = 600  # 10 minutes

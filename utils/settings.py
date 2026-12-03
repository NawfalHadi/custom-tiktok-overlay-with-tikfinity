import json
import logging
from pathlib import Path
import threading

from utils.config import (
    APP_DIR,
    CHAT_POINT_REWARD,
    COIN_TO_POINT_MULTIPLIER,
    DAILY_POINT_REWARD,
    MEMBER_POINT_MULTIPLIER,
    OFFLINE_POLL_INTERVAL,
    STREAK_TARGET_COINS,
    TIKTOK_UNIQUE_ID,
    WATCH_TIME_REWARD,
)

logger = logging.getLogger(__name__)

SETTINGS_PATH = APP_DIR / "datas" / "settings.json"

DEFAULT_SETTINGS = {
    "tiktok_unique_id": TIKTOK_UNIQUE_ID,
    "offline_poll_interval": OFFLINE_POLL_INTERVAL,
    "streak_target_coins": STREAK_TARGET_COINS,
    "jar_target_coins": 100,
    "jar_challenge_text": "Challenge: joget 10 detik!",
    "liker_reward_1": 500,
    "liker_reward_2": 250,
    "liker_reward_3": 100,
    "coin_to_point_multiplier": COIN_TO_POINT_MULTIPLIER,
    "member_point_multiplier": MEMBER_POINT_MULTIPLIER,
    "chat_point_reward": CHAT_POINT_REWARD,
    "daily_point_reward": DAILY_POINT_REWARD,
    "watch_time_reward": WATCH_TIME_REWARD,
}

_INT_LIMITS = {
    "offline_poll_interval": (5, 300),
    "streak_target_coins": (1, 1000000),
    "jar_target_coins": (1, 10000000),
    "liker_reward_1": (0, 1000000),
    "liker_reward_2": (0, 1000000),
    "liker_reward_3": (0, 1000000),
    "coin_to_point_multiplier": (1, 10000),
    "chat_point_reward": (0, 100000),
    "daily_point_reward": (0, 100000),
    "watch_time_reward": (0, 100000),
}

_lock = threading.Lock()
_settings = None


def _coerce_value(key, raw_value):
    default = DEFAULT_SETTINGS[key]
    if key in _INT_LIMITS:
        lo, hi = _INT_LIMITS[key]
        try:
            val = int(float(raw_value))
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, val))
    if key == "member_point_multiplier":
        try:
            val = float(raw_value)
        except (TypeError, ValueError):
            return default
        return round(max(1.0, min(10.0, val)), 2)
    if key == "tiktok_unique_id":
        cleaned = str(raw_value or "").strip().lstrip("@").strip()
        return f"@{cleaned}" if cleaned else default
    if key == "jar_challenge_text":
        return str(raw_value or "").strip()
    return raw_value


def _load_unlocked(path=None):
    target = Path(path) if path is not None else SETTINGS_PATH
    merged = dict(DEFAULT_SETTINGS)
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for key in DEFAULT_SETTINGS:
                    if key in raw:
                        merged[key] = _coerce_value(key, raw[key])
        except Exception:
            logger.warning("Failed to read %s; using default settings.", target)
    return merged


def _ensure_loaded():
    global _settings
    if _settings is None:
        _settings = _load_unlocked()


def get_settings():
    """Return a copy of all active runtime settings."""
    with _lock:
        _ensure_loaded()
        return dict(_settings)


def get_setting(key, default=None):
    """Return a single runtime setting value."""
    with _lock:
        _ensure_loaded()
        return _settings.get(key, default)


def update_settings(updates, persist=True, path=None):
    """Validate, apply, and optionally persist settings to datas/settings.json."""
    global _settings
    with _lock:
        _ensure_loaded()
        for key, value in (updates or {}).items():
            if key in DEFAULT_SETTINGS:
                _settings[key] = _coerce_value(key, value)
        snapshot = dict(_settings)

    if persist:
        target = Path(path) if path is not None else SETTINGS_PATH
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        except Exception:
            logger.exception("Failed to save settings to %s", target)

    return snapshot


def reset_settings(persist=False, path=None):
    """Reset runtime settings back to defaults."""
    return update_settings(dict(DEFAULT_SETTINGS), persist=persist, path=path)


def get_public_overlay_settings():
    """Return only non-sensitive settings safe to expose to OBS/TikTok Studio overlays."""
    s = get_settings()
    return {
        "streak_target_coins": s["streak_target_coins"],
        "jar_target_coins": s["jar_target_coins"],
        "jar_challenge_text": s["jar_challenge_text"],
        "liker_rewards": [s["liker_reward_1"], s["liker_reward_2"], s["liker_reward_3"]],
    }

from datetime import datetime
import logging
import threading

from utils.config import MEMBER_GIFT_ID, STREAK_TARGET_COINS
from utils.db import add_member, db_connection, get_or_create_viewer
from utils.extensions import socketio
from utils.settings import get_setting
from utils.state import update_upeti_state

logger = logging.getLogger(__name__)

_streak_lock = threading.Lock()
_streak_day = None
_user_streaks = {}      # { username_lower: progress_towards_target_today }
_user_today_coins = {}  # { username_lower: total_coins_sent_today }


def _today_str(day=None):
    return day or datetime.now().strftime("%Y-%m-%d")


def _ensure_streak_day_unlocked(target_day):
    global _streak_day
    if _streak_day != target_day:
        _user_streaks.clear()
        _user_today_coins.clear()
        _streak_day = target_day


def record_today_gift_coins(username, coins, day=None):
    """Accumulate total gift coins sent by a viewer today (for Eggy reaction tiers)."""
    coin_amount = max(0, int(coins))
    target_day = _today_str(day)
    key = str(username or "user").strip().lower()
    with _streak_lock:
        _ensure_streak_day_unlocked(target_day)
        new_total = _user_today_coins.get(key, 0) + coin_amount
        _user_today_coins[key] = new_total
        return new_total


def get_user_today_coins(username, day=None):
    target_day = _today_str(day)
    key = str(username or "user").strip().lower()
    with _streak_lock:
        _ensure_streak_day_unlocked(target_day)
        return _user_today_coins.get(key, 0)


def log_and_calculate_streak(username, diamond_count, repeat_count, day=None, target_coins=None):
    """Accumulate gift coins for today per user; reset to 0 once reaching target_coins."""
    coin_value = max(0, int(diamond_count)) * max(1, int(repeat_count))
    target = max(1, int(target_coins if target_coins is not None else get_setting("streak_target_coins", STREAK_TARGET_COINS)))
    target_day = _today_str(day)
    key = str(username or "user").strip().lower()

    with _streak_lock:
        _ensure_streak_day_unlocked(target_day)
        new_total = _user_streaks.get(key, 0) + coin_value
        if new_total >= target:
            # Reached goal: reset stored progress to 0 so the next gift starts counting again
            _user_streaks[key] = 0
            reached = True
        else:
            _user_streaks[key] = new_total
            reached = False

    logger.info(
        "[STREAK] @%s added %d coins. Daily progress: %d/%d%s",
        username,
        coin_value,
        new_total,
        target,
        " (GOAL! Resetting to 0)" if reached else "",
    )
    return new_total


def reset_streaks():
    """Clear in-memory daily streak & today-coins state."""
    global _streak_day
    with _streak_lock:
        _user_streaks.clear()
        _user_today_coins.clear()
        _streak_day = None


def process_member_gift(username, profile_url=""):
    try:
        with db_connection() as conn:
            viewer = get_or_create_viewer(conn, username, profile_url)
            if not viewer:
                logger.error("Cannot add member: viewer '%s' could not be loaded.", username)
                return

            viewer_id = viewer[0]
            if add_member(conn, viewer_id):
                logger.info("[NEW MEMBER] '%s' (Viewer ID: %s) added to tb_members.", username, viewer_id)
            else:
                logger.debug("[INFO] '%s' is already in tb_members.", username)
    except Exception:
        logger.exception("[DATABASE ERROR] Failed to add member '%s'", username)


def emit_gift_streak(username, avatar_url, gift_name, diamond_count, repeat_count):
    """Calculate cumulative daily gift streak and broadcast HUD / Upeti transition events."""
    target_coins = max(1, int(get_setting("streak_target_coins", STREAK_TARGET_COINS)))
    total_streak = log_and_calculate_streak(
        username,
        diamond_count,
        repeat_count,
        target_coins=target_coins,
    )

    socketio.emit("streak_update", {
        "username": username,
        "avatarUrl": avatar_url,
        "currentCoins": min(total_streak, target_coins),
        "targetCoins": target_coins,
        "giftName": gift_name,
    })

    if total_streak >= target_coins:
        state = update_upeti_state(
            username=username,
            avatarUrl=avatar_url,
            giftName=gift_name,
            giftCount=total_streak,
            active=True,
        )
        socketio.emit("trigger_upeti_transition", state)
        socketio.emit("update_upeti_state", state)

    return total_streak


def detect_gift(res):
    """Parse and validate a TikTok/TikFinity gift event payload.

    Returns a normalized dict with coin totals and combo completion status,
    or None if the payload is not a valid gift event.
    """
    if not isinstance(res, dict) or res.get("event") != "gift":
        return None

    data = res.get("data")
    if not isinstance(data, dict):
        return None

    try:
        diamond_count = int(data.get("diamondCount", 0))
        repeat_count = int(data.get("repeatCount", 1))
    except (TypeError, ValueError) as error:
        logger.warning("[GIFT PROCESSOR] Invalid gift payload: %s", error)
        return None

    if diamond_count < 0 or repeat_count < 1:
        return None

    username = str(data.get("uniqueId") or data.get("nickname") or "User")
    avatar_url = str(data.get("profilePictureUrl") or "")
    gift_name = str(data.get("giftName") or "Special Gift")
    gift_id = data.get("giftId")
    gift_type = data.get("giftType")
    repeat_end = data.get("repeatEnd", True)

    # Streakable gifts (giftType == 1) emit intermediate ticks with repeatEnd=False.
    is_combo_end = (gift_type != 1) or bool(repeat_end)
    coins = diamond_count * repeat_count

    return {
        "username": username,
        "avatar_url": avatar_url,
        "gift_id": gift_id,
        "gift_name": gift_name,
        "diamond_count": diamond_count,
        "repeat_count": repeat_count,
        "coins": coins,
        "is_combo_end": is_combo_end,
    }


def emit_jar_gift(username, coins, gift_name="Special Gift", repeat_count=1, avatar_url="", today_coins=None):
    """Broadcast a detected gift's coin increase and viewer's daily total to the Jar Overlay HUD."""
    coin_amount = int(coins)
    if coin_amount <= 0:
        return None

    accumulated = (
        int(today_coins)
        if today_coins is not None
        else record_today_gift_coins(username, coin_amount)
    )

    payload = {
        "username": username,
        "coins": coin_amount,
        "todayCoins": accumulated,
        "giftName": gift_name,
        "repeatCount": max(1, int(repeat_count)),
        "avatarUrl": avatar_url,
    }
    socketio.emit("jar_gift", payload)
    logger.info(
        "[JAR GIFT] @%s sent %s x%d (+%d coins | today: %d)",
        username,
        gift_name,
        payload["repeatCount"],
        coin_amount,
        accumulated,
    )
    return payload


def process_gift_event(res):
    """Handle a TikTok gift event in-process without loopback HTTP/Socket.IO calls."""
    gift = detect_gift(res)
    if not gift:
        return

    if gift["gift_id"] == MEMBER_GIFT_ID:
        process_member_gift(gift["username"], gift["avatar_url"])

    if gift["diamond_count"] > 0 and gift["is_combo_end"]:
        emit_gift_streak(
            username=gift["username"],
            avatar_url=gift["avatar_url"],
            gift_name=gift["gift_name"],
            diamond_count=gift["diamond_count"],
            repeat_count=gift["repeat_count"],
        )

        if gift["coins"] > 0:
            emit_jar_gift(
                username=gift["username"],
                coins=gift["coins"],
                gift_name=gift["gift_name"],
                repeat_count=gift["repeat_count"],
                avatar_url=gift["avatar_url"],
            )

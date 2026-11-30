from collections import defaultdict, deque
import logging
import threading
import time

from utils.config import MEMBER_GIFT_ID, STREAK_TARGET_COINS, STREAK_WINDOW
from utils.db import add_member, db_connection, get_or_create_viewer
from utils.extensions import socketio
from utils.state import update_upeti_state

logger = logging.getLogger(__name__)

_streak_lock = threading.Lock()
_user_streaks = defaultdict(deque)  # { username: deque[(timestamp, coins)] }


def _prune_expired_streaks(now_ts):
    cutoff = now_ts - STREAK_WINDOW
    empty_users = []
    for user, entries in _user_streaks.items():
        while entries and entries[0][0] < cutoff:
            entries.popleft()
        if not entries:
            empty_users.append(user)
    for user in empty_users:
        del _user_streaks[user]


def log_and_calculate_streak(username, diamond_count, repeat_count, now_ts=None):
    """Record a gift in the 5-second sliding window and return the user's window total."""
    ts = time.time() if now_ts is None else now_ts
    coin_value = max(0, int(diamond_count)) * max(1, int(repeat_count))

    with _streak_lock:
        _prune_expired_streaks(ts)
        entries = _user_streaks[username]
        entries.append((ts, coin_value))
        active_streak_coins = sum(coins for _, coins in entries)

    logger.info(
        "[STREAK] @%s added %d coins. %.0fs window total: %d coins.",
        username,
        coin_value,
        STREAK_WINDOW,
        active_streak_coins,
    )
    return active_streak_coins


def reset_streaks():
    """Clear in-memory streak state (primarily for tests)."""
    with _streak_lock:
        _user_streaks.clear()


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
    """Calculate sliding gift streak and broadcast HUD / Upeti transition events."""
    total_streak = log_and_calculate_streak(username, diamond_count, repeat_count)

    socketio.emit("streak_update", {
        "username": username,
        "avatarUrl": avatar_url,
        "currentCoins": total_streak,
        "targetCoins": STREAK_TARGET_COINS,
        "giftName": gift_name,
    })

    if total_streak >= STREAK_TARGET_COINS:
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


def emit_jar_gift(username, coins, gift_name="Special Gift", repeat_count=1, avatar_url=""):
    """Broadcast a detected gift's coin increase to the Jar Overlay HUD."""
    coin_amount = int(coins)
    if coin_amount <= 0:
        return None

    payload = {
        "username": username,
        "coins": coin_amount,
        "giftName": gift_name,
        "repeatCount": max(1, int(repeat_count)),
        "avatarUrl": avatar_url,
    }
    socketio.emit("jar_gift", payload)
    logger.info(
        "[JAR GIFT] @%s sent %s x%d (+%d coins)",
        username,
        gift_name,
        payload["repeatCount"],
        coin_amount,
    )
    return payload


def process_gift_event(res):
    """Handle a TikTok gift event in-process without loopback HTTP/Socket.IO calls."""
    gift = detect_gift(res)
    if not gift:
        return

    if gift["gift_id"] == MEMBER_GIFT_ID:
        process_member_gift(gift["username"], gift["avatar_url"])

    if gift["diamond_count"] > 0:
        emit_gift_streak(
            username=gift["username"],
            avatar_url=gift["avatar_url"],
            gift_name=gift["gift_name"],
            diamond_count=gift["diamond_count"],
            repeat_count=gift["repeat_count"],
        )

        if gift["is_combo_end"] and gift["coins"] > 0:
            emit_jar_gift(
                username=gift["username"],
                coins=gift["coins"],
                gift_name=gift["gift_name"],
                repeat_count=gift["repeat_count"],
                avatar_url=gift["avatar_url"],
            )

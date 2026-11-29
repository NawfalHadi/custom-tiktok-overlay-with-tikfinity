import logging

from background.streak_process import log_and_calculate_streak
from utils.config import MEMBER_GIFT_ID, STREAK_TARGET_COINS
from utils.db import add_member, db_connection, get_or_create_viewer
from utils.extensions import socketio
from utils.state import update_upeti_state

logger = logging.getLogger(__name__)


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


def process_gift_event(res):
    """Handle a TikTok gift event in-process without loopback HTTP/Socket.IO calls."""
    if not res or res.get("event") != "gift":
        return

    try:
        data = res.get("data") or {}
        username = data.get("uniqueId") or data.get("nickname") or "User"
        avatar_url = data.get("profilePictureUrl") or ""
        diamond_count = int(data.get("diamondCount", 0))
        repeat_count = int(data.get("repeatCount", 1))

        if data.get("giftId") == MEMBER_GIFT_ID:
            process_member_gift(username, avatar_url)

        if diamond_count > 0:
            emit_gift_streak(
                username=username,
                avatar_url=avatar_url,
                gift_name=data.get("giftName", "Special Gift"),
                diamond_count=diamond_count,
                repeat_count=repeat_count,
            )
    except (TypeError, ValueError) as error:
        logger.warning("[GIFT PROCESSOR] Invalid gift payload: %s", error)

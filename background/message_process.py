from datetime import datetime
import logging
import threading
import time

from controller.auth_controller import verify_code_from_tiktok
from utils.config import MEMBER_GIFT_ID, USER_COOLDOWN
from utils.db import (
    db_connection,
    find_viewer_detail,
    get_or_create_viewer,
    update_profile_picture_viewer,
)
from utils.extensions import socketio

logger = logging.getLogger(__name__)

DEFAULT_AVATAR = "https://via.placeholder.com/150"

_cooldown_lock = threading.Lock()
points_cooldown = {}  # { username: timestamp }

_comment_listeners_lock = threading.Lock()
_comment_listeners = []


def register_comment_listener(callback):
    """Register an in-process callback(comment_payload) for incoming chat comments."""
    with _comment_listeners_lock:
        if callback not in _comment_listeners:
            _comment_listeners.append(callback)


def unregister_comment_listener(callback):
    """Remove a previously registered comment callback."""
    with _comment_listeners_lock:
        if callback in _comment_listeners:
            _comment_listeners.remove(callback)


def emit_comment(data, user, avatar):
    """Send a chat message, with emotes and badges, to the moderator panel and desktop UI."""
    msg = data.get("comment", "")
    payload = {
        "id": int(time.time() * 1000),
        "username": user,
        "time": datetime.now().strftime("%H:%M"),
        "message": msg,
        "avatarUrl": avatar,
        "segments": build_segments(msg, build_emotes(data)),
        "badges": build_badges(data),
    }
    socketio.emit("new_comment", payload)

    with _comment_listeners_lock:
        listeners = list(_comment_listeners)
    for callback in listeners:
        try:
            callback(dict(payload))
        except Exception:
            logger.exception("Error in comment listener callback")


def build_emotes(data):
    """Collect emote images and their positions in the message."""
    emotes = []
    for e in data.get("emotes") or []:
        url = ((e.get("emote") or {}).get("image") or {}).get("imageUrl", "")
        if url:
            emotes.append({"position": int(e.get("placeInComment", 0)), "url": url})
    return emotes


def build_segments(text, emotes):
    """Split the message into text and emote parts, in order."""
    segments, last = [], 0
    for e in sorted(emotes, key=lambda x: x["position"]):
        pos = min(max(e["position"], 0), len(text))
        if pos > last:
            segments.append({"type": "text", "value": text[last:pos]})
        segments.append({"type": "emote", "url": e["url"]})
        last = pos
    if last < len(text):
        segments.append({"type": "text", "value": text[last:]})
    return segments


def build_badges(data):
    """Short labels for the viewer's status, shown next to their name."""
    identity = data.get("userIdentity") or {}
    badges = []
    if identity.get("isAnchor"):
        badges.append("HOST")
    if data.get("isModerator") or identity.get("isModeratorOfAnchor"):
        badges.append("MOD")
    if data.get("isSubscriber") or identity.get("isSubscriberOfAnchor"):
        badges.append("SUB")
    if identity.get("isGiftGiverOfAnchor"):
        badges.append("GIFTER")
    if data.get("topGifterRank"):
        badges.append(f"TOP {data['topGifterRank']}")
    if data.get("gifterLevel"):
        badges.append(f"LV {data['gifterLevel']}")
    return badges


def join_viewer(user, profile_url):
    """Ensure a viewer and their stats row exist in SQLite."""
    try:
        with db_connection() as conn:
            get_or_create_viewer(conn, user, profile_url)
    except Exception:
        logger.exception("[DATABASE ERROR] Failed to register viewer '%s'", user)


def change_profile_picture(user, new_profile_url):
    """Update a viewer's profile picture in the database (once per day)."""
    try:
        with db_connection() as conn:
            updated = update_profile_picture_viewer(conn, user, new_profile_url)
        if updated:
            logger.info("[PROFILE PIC] Updated profile picture for '%s'", user)
    except Exception:
        logger.exception("[DATABASE ERROR] Failed to update profile picture for '%s'", user)


def _prune_cooldowns(now):
    cutoff = now - USER_COOLDOWN
    stale = [u for u, ts in points_cooldown.items() if ts < cutoff]
    for u in stale:
        del points_cooldown[u]


def handle_points_command(user, profile_url):
    current_time = time.time()

    with _cooldown_lock:
        if len(points_cooldown) > 500:
            _prune_cooldowns(current_time)
        last_used = points_cooldown.get(user)
        if last_used is not None and (current_time - last_used) < USER_COOLDOWN:
            remaining = int(USER_COOLDOWN - (current_time - last_used))
            logger.debug("[POINTS COOLDOWN] @%s must wait %ds.", user, remaining)
            return
        points_cooldown[user] = current_time

    points = 0
    avatar = profile_url
    try:
        with db_connection() as conn:
            row = find_viewer_detail(conn, user)
            if row:
                avatar = row[2] or profile_url
                points = row[3] if row[3] is not None else 0
    except Exception:
        logger.exception("[DATABASE ERROR] Failed to get points for '%s'", user)

    logger.info("[POINTS CHECK] @%s has %d points. Triggering banner.", user, points)
    socketio.emit("trigger_points_check", {
        "username": user,
        "points": points,
        "avatarUrl": avatar,
    })


def process_message_event(res):
    """Handle chat, follow, gift registration, and member events in-process."""
    if not res:
        return

    event = res.get("event")
    data = res.get("data") or {}
    profile_url = data.get("profilePictureUrl") or DEFAULT_AVATAR
    user = data.get("uniqueId") or data.get("nickname") or "User"

    if event == "chat":
        msg = data.get("comment", "")
        logger.debug("[CHAT] %s: %s", user, msg)
        emit_comment(data, user, profile_url)

        msg_stripped = msg.strip()
        msg_lower = msg_stripped.lower()

        if "!join" in msg_lower:
            join_viewer(user, profile_url)

        if msg_lower.startswith("!verify"):
            parts = msg_stripped.split()
            if len(parts) >= 2:
                logger.info("[VERIFY COMMAND] From @%s", user)
                verify_code_from_tiktok(user, parts[1], profile_url=profile_url)

        if msg_lower.startswith("!points") or msg_lower.startswith("!poin"):
            handle_points_command(user, profile_url)

        if msg_lower.startswith("!refimg") or msg_lower.startswith("!update"):
            change_profile_picture(user, profile_url)

    elif event == "follow":
        if data.get("uniqueId"):
            logger.info("[FOLLOW] '%s' followed.", user)
            join_viewer(user, profile_url)

    elif event == "gift":
        if data.get("giftId") == MEMBER_GIFT_ID:
            logger.info("[GIFT] '%s' sent member gift ID %s.", user, MEMBER_GIFT_ID)
        join_viewer(user, profile_url)

    elif event == "member":
        if data.get("uniqueId"):
            logger.debug("[MEMBER] '%s' joined the stream.", user)

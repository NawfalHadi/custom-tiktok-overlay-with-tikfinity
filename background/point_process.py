from datetime import datetime
import logging
import threading
import time

from utils.config import (
    ACTIVITY_TIMEOUT,
    CHAT_POINT_REWARD,
    COIN_TO_POINT_MULTIPLIER,
    COOLDOWN_SECONDS,
    DAILY_POINT_REWARD,
    LEADERBOARD_INTERVAL,
    MIN_MESSAGE_LENGTH,
    WATCH_TIME_INTERVAL,
    WATCH_TIME_REWARD,
)
from utils.db import (
    add_daily_points,
    add_points,
    db_connection,
    find_viewer,
    get_leaderboards,
    get_or_create_viewer,
    member_multiplier,
)
from utils.extensions import socketio
from utils.settings import get_setting

logger = logging.getLogger(__name__)

_state_lock = threading.Lock()
last_chat_times = {}  # { username: last_chat_point_timestamp }
active_viewers = {}   # { username: last_activity_timestamp }


def gift_tier(coin_value):
    """Return (label, gift multiplier) for a gift's coin value."""
    if coin_value < 5:
        return "small gift", 1.0
    if coin_value < 20:
        return "medium gift", 1.15
    if coin_value < 50:
        return "large gift", 1.2
    return "special gift", 1.4


def award_points(username, coin_value, gift_multiplier=1.0, profile_url=""):
    with db_connection() as conn:
        viewer = get_or_create_viewer(conn, username, profile_url)
        if viewer is None:
            return 0

        viewer_id, _, is_member = viewer
        coin_mult = get_setting("coin_to_point_multiplier", COIN_TO_POINT_MULTIPLIER)
        points = int(
            coin_value
            * coin_mult
            * member_multiplier(is_member)
            * gift_multiplier
        )
        if points > 0:
            add_points(conn, viewer_id, points)
            add_daily_points(conn, viewer_id, points)
        return points


def award_chat_points(username):
    now = time.time()
    with _state_lock:
        last = last_chat_times.get(username)
        if last is not None and now - last < COOLDOWN_SECONDS:
            return False
        last_chat_times[username] = now

    with db_connection() as conn:
        viewer = find_viewer(conn, username)
        if viewer is None:
            return False

        viewer_id, _, is_member = viewer
        chat_reward = get_setting("chat_point_reward", CHAT_POINT_REWARD)
        points = int(chat_reward * member_multiplier(is_member))
        add_points(conn, viewer_id, points)
        add_daily_points(conn, viewer_id, points)
    return True


def handle_daily_checkin(username):
    today = datetime.now().strftime("%Y-%m-%d")
    with db_connection() as conn:
        viewer = find_viewer(conn, username)
        if viewer is None:
            return False

        viewer_id, last_claim, is_member = viewer
        if last_claim == today:
            return False

        daily_reward = get_setting("daily_point_reward", DAILY_POINT_REWARD)
        points = int(daily_reward * member_multiplier(is_member))
        conn.execute(
            "UPDATE tb_viewers SET last_daily_claim = ? WHERE id = ?",
            (today, viewer_id),
        )
        add_points(conn, viewer_id, points)
        add_daily_points(conn, viewer_id, points, day=today)
    logger.info("[DAILY CHECK-IN] @%s earned %d points.", username, points)
    return True


def record_activity(username):
    with _state_lock:
        active_viewers[username] = time.time()


def _prune_and_get_eligible(now):
    """Prune expired entries from active_viewers & last_chat_times and return active usernames."""
    with _state_lock:
        stale_viewers = [u for u, ts in active_viewers.items() if now - ts > ACTIVITY_TIMEOUT]
        for u in stale_viewers:
            del active_viewers[u]

        stale_chats = [u for u, ts in last_chat_times.items() if now - ts > COOLDOWN_SECONDS * 2]
        for u in stale_chats:
            del last_chat_times[u]

        return list(active_viewers.keys())


def watch_time_worker():
    """Periodically award passive points to recently active viewers in a single batched query."""
    while True:
        time.sleep(WATCH_TIME_INTERVAL)
        now = time.time()
        eligible = _prune_and_get_eligible(now)
        if not eligible:
            continue

        today = datetime.now().strftime("%Y-%m-%d")
        logger.info("[WATCH TIME] Awarding passive points to %d active viewers...", len(eligible))
        try:
            with db_connection() as conn:
                placeholders = ",".join("?" for _ in eligible)
                lower_names = [u.lower() for u in eligible]
                rows = conn.execute(
                    f"""
                    SELECT v.id, EXISTS(
                        SELECT 1 FROM tb_members AS m WHERE m.id_viewer = v.id
                    ) AS is_member
                    FROM tb_viewers AS v
                    WHERE LOWER(v.username) IN ({placeholders})
                    """,
                    lower_names,
                ).fetchall()

                watch_reward = get_setting("watch_time_reward", WATCH_TIME_REWARD)
                for viewer_id, is_member in rows:
                    points = int(watch_reward * member_multiplier(is_member))
                    add_points(conn, viewer_id, points)
                    add_daily_points(conn, viewer_id, points, day=today)
        except Exception:
            logger.exception("[WATCH TIME ERROR] Failed to award passive points")


def leaderboard_worker():
    """Periodically build both leaderboards and push them to the overlay."""
    while True:
        time.sleep(LEADERBOARD_INTERVAL)
        try:
            socketio.emit("leaderboard_update", get_leaderboards())
        except Exception:
            logger.exception("[LEADERBOARD ERROR] Failed to push leaderboard update")


def process_point_event(res):
    """Handle point-earning TikTok events in-process."""
    if not res:
        return

    try:
        event_type = res.get("event")
        data = res.get("data") or {}
        username = data.get("uniqueId") or data.get("nickname") or "User"
        profile_url = data.get("profilePictureUrl") or ""

        if username != "User":
            record_activity(username)

        if event_type == "gift":
            coin_value = int(data.get("diamondCount", 0))
            label, gift_multiplier = gift_tier(coin_value)
            award_points(username, coin_value, gift_multiplier, profile_url=profile_url)
            logger.info("[POINT PROCESSOR] %s sent a %s (%d coins)", username, label, coin_value)

        elif event_type in ("chat", "comment"):
            message = data.get("comment") or data.get("message") or ""
            msg_clean = message.strip().lower()

            if msg_clean in ("!daily", "!absen"):
                handle_daily_checkin(username)
            elif msg_clean.startswith("!"):
                pass
            elif len(message.strip()) >= MIN_MESSAGE_LENGTH:
                if award_chat_points(username):
                    logger.debug("[CHAT POINT] @%s earned active chat points.", username)

        elif event_type in ("follow", "member"):
            logger.debug("[STREAM EVENT] @%s triggered %s.", username, event_type)

    except (TypeError, ValueError) as error:
        logger.warning("[POINT PROCESSOR] Invalid value: %s", error)
    except Exception:
        logger.exception("[POINT PROCESSOR] Failed to process event")


def start_point_workers():
    """Start periodic background workers (watch-time + leaderboard pusher)."""
    threading.Thread(target=watch_time_worker, name="watch-time-worker", daemon=True).start()
    threading.Thread(target=leaderboard_worker, name="leaderboard-worker", daemon=True).start()
    logger.info("[POINT PROCESSOR] Watch-time and leaderboard workers started.")

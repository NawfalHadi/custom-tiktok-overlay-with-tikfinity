from datetime import datetime
import logging
import threading

from utils.db import add_daily_points, add_points, db_connection, find_viewer
from utils.extensions import socketio
from utils.settings import get_settings

logger = logging.getLogger(__name__)

TOP_LIKERS_LIMIT = 5

_likes_lock = threading.Lock()
_likes_day = None
_daily_likes = {}  # { username_lower: {"username": str, "avatar": str, "likes": int} }
_awarded_days = set()


def _today_str(day=None):
    return day or datetime.now().strftime("%Y-%m-%d")


def _ensure_day_unlocked(target_day):
    global _likes_day
    if _likes_day != target_day:
        _daily_likes.clear()
        _likes_day = target_day


def record_likes(username, count, avatar_url="", day=None):
    """Add likes to a viewer's tally for today only and return the updated total."""
    clean_name = str(username or "").strip()
    try:
        like_count = int(count)
    except (TypeError, ValueError):
        return 0
    if not clean_name or like_count <= 0:
        return 0

    target_day = _today_str(day)
    key = clean_name.lower()

    with _likes_lock:
        _ensure_day_unlocked(target_day)
        entry = _daily_likes.get(key)
        if entry is None:
            entry = {"username": clean_name, "avatar": avatar_url or "", "likes": 0}
            _daily_likes[key] = entry
        entry["likes"] += like_count
        if avatar_url:
            entry["avatar"] = avatar_url
        return entry["likes"]


def get_top_likers(limit=TOP_LIKERS_LIMIT, day=None):
    """Return today's top likers sorted descending (default top 5)."""
    target_day = _today_str(day)
    with _likes_lock:
        _ensure_day_unlocked(target_day)
        ranked = sorted(
            _daily_likes.values(),
            key=lambda item: (-item["likes"], item["username"].lower()),
        )[:limit]
        return [
            {
                "rank": idx + 1,
                "username": item["username"],
                "avatar": item["avatar"],
                "likes": item["likes"],
            }
            for idx, item in enumerate(ranked)
        ]


def get_likers_payload(limit=TOP_LIKERS_LIMIT, day=None):
    """Return the full JSON payload consumed by /api/likers and /likers-hud."""
    target_day = _today_str(day)
    settings = get_settings()
    return {
        "day": target_day,
        "likers": get_top_likers(limit=limit, day=target_day),
        "rewards": [
            settings["liker_reward_1"],
            settings["liker_reward_2"],
            settings["liker_reward_3"],
        ],
    }


def process_like_event(res):
    """Handle a normalized TikTok 'like' event in-process and broadcast /likers-hud updates."""
    if not isinstance(res, dict) or res.get("event") != "like":
        return None

    data = res.get("data") or {}
    username = str(data.get("uniqueId") or data.get("nickname") or "").strip()
    avatar_url = str(data.get("profilePictureUrl") or "")
    try:
        like_count = int(data.get("likeCount", 1))
    except (TypeError, ValueError):
        like_count = 1

    if not username or username == "User" or like_count <= 0:
        return None

    record_likes(username, like_count, avatar_url=avatar_url)
    payload = get_likers_payload()
    socketio.emit("likers_update", payload)
    return payload


def award_top_likers_rewards(day=None, force=False):
    """Award Top 3 likers for today (default 500, 250, 100 pts) ONLY if they have !join'ed (in tb_viewers)."""
    target_day = _today_str(day)
    with _likes_lock:
        if not force and target_day in _awarded_days:
            return {"day": target_day, "already_awarded": True, "awarded": [], "skipped": []}

    top3 = get_top_likers(limit=3, day=target_day)
    if not top3:
        return {"day": target_day, "already_awarded": False, "awarded": [], "skipped": []}

    settings = get_settings()
    rewards = [
        settings["liker_reward_1"],
        settings["liker_reward_2"],
        settings["liker_reward_3"],
    ]

    awarded = []
    skipped = []

    with db_connection() as conn:
        for idx, entry in enumerate(top3):
            reward_pts = rewards[idx] if idx < len(rewards) else 0
            username = entry["username"]
            if reward_pts <= 0:
                continue

            viewer = find_viewer(conn, username)
            if viewer is None:
                skipped.append({
                    "rank": idx + 1,
                    "username": username,
                    "likes": entry["likes"],
                    "reason": "Not registered (!join required)",
                })
                logger.info(
                    "[LIKERS REWARD] Skipped #%d @%s (%d likes) — has not !join'ed.",
                    idx + 1,
                    username,
                    entry["likes"],
                )
                continue

            viewer_id = viewer[0]
            add_points(conn, viewer_id, reward_pts)
            add_daily_points(conn, viewer_id, reward_pts, day=target_day)
            awarded.append({
                "rank": idx + 1,
                "username": username,
                "likes": entry["likes"],
                "points": reward_pts,
            })
            logger.info(
                "[LIKERS REWARD] Awarded #%d @%s +%d pts (%d likes today)!",
                idx + 1,
                username,
                reward_pts,
                entry["likes"],
            )

    with _likes_lock:
        _awarded_days.add(target_day)

    return {"day": target_day, "already_awarded": False, "awarded": awarded, "skipped": skipped}


def reset_daily_likes():
    """Clear today's like counts and reward status."""
    global _likes_day
    with _likes_lock:
        _daily_likes.clear()
        _awarded_days.clear()
        _likes_day = None
    socketio.emit("likers_update", get_likers_payload())

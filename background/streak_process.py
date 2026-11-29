from collections import defaultdict, deque
import logging
import threading
import time

from utils.config import STREAK_WINDOW

logger = logging.getLogger(__name__)

_streak_lock = threading.Lock()
_user_streaks = defaultdict(deque)  # { username: deque[(timestamp, coins)] }


def _prune_expired(now_ts):
    """Remove entries older than STREAK_WINDOW and drop empty user keys."""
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
    """Record a gift in the sliding 5-second window and return the user's window total."""
    ts = time.time() if now_ts is None else now_ts
    coin_value = max(0, int(diamond_count)) * max(1, int(repeat_count))

    with _streak_lock:
        _prune_expired(ts)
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
